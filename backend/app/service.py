"""任务调度服务：负责创建任务、驱动 Graph、推送进度、记录数据中台。"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime
from pathlib import Path

from langgraph.types import Command

from . import db
from .config import settings
from .context import reset_context, set_context
from .db import create_task, get_task, record_event, update_task
from .graph import get_graph
from .monitor import monitor
from .state import ResearchState

logger = logging.getLogger(__name__)

# 正在运行的任务（内存态；生产可换 Redis / Celery）
_running: dict[str, asyncio.Task] = {}


async def _event_recorder(task_id: str, thread_id: str, queue: asyncio.Queue) -> None:
    """把 monitor 广播的事件持久化到 SQLite，供看板查询。"""
    while True:
        event = await queue.get()
        if event is None:
            break
        record_event(
            task_id, thread_id,
            event.get("event", ""), event.get("message", ""), event.get("data", {}),
        )
        if event.get("event") == "progress":
            update_task(
                task_id,
                progress=int(event.get("data", {}).get("progress", 0)),
                current_step=event.get("data", {}).get("step", ""),
            )


async def _drive_graph(task_id: str, thread_id: str, query: str,
                       decision: dict | None = None) -> None:
    """驱动图执行。decision=None 首次启动；否则从 human_gate 断点恢复。"""
    tokens = set_context(thread_id, task_id)
    queue = await monitor.subscribe(thread_id)
    recorder = asyncio.create_task(_event_recorder(task_id, thread_id, queue))
    start = time.perf_counter()
    config = {"configurable": {"thread_id": task_id}}

    try:
        if decision is None:
            initial: ResearchState = {
                "query": query,
                "task_id": task_id,
                "thread_id": thread_id,
                "todo_list": [],
                "search_results": [],
                "search_round": 0,
                "draft": "",
                "feedback": "",
                "score": 0.0,
                "passed": False,
                "revision_number": 0,
                "progress": 0,
                "current_step": "初始化",
                "messages": [],
                "events": [],
            }
            graph = await get_graph()
            result = await graph.ainvoke(initial, config=config)
        else:
            # 断点续跑：Command(resume=...) 把人工决定送回 interrupt() 处
            graph = await get_graph()
            result = await graph.ainvoke(Command(resume=decision), config=config)

        # interrupt() 触发时 ainvoke 会正常返回，state 里带 __interrupt__
        if result.get("__interrupt__"):
            update_task(task_id, status="waiting_approval", progress=90,
                        current_step="等待人工审批")
            await monitor.emit("approval_required", "报告已审核完成，等待人工批准", {
                "task_id": task_id, "score": result.get("score", 0),
                "approval_info": str(result["__interrupt__"][0].value)[:500],
            })
            logger.info("任务 %s 在 human_gate 暂停，等待人工审批", task_id)

    except asyncio.CancelledError:
        # 用户主动中止：状态已由 cancel_research() 落库为 cancelled，
        # 这里不要向上抛，确保 finally 里的事件落库 / 取消订阅能完整执行。
        logger.info("任务 %s 已被用户中止", task_id)
    except Exception as exc:
        logger.exception("任务 %s 执行失败", task_id)
        update_task(task_id, status="failed", error=str(exc))
        await monitor.emit("error", f"任务失败: {exc}", {"task_id": task_id})

    finally:
        elapsed = int((time.perf_counter() - start) * 1000)
        task = get_task(task_id) or {}
        # 中断的任务不算失败：waiting_approval / success / max_revisions 都保留
        if task.get("status") == "running":
            update_task(task_id, status="failed", duration_ms=elapsed,
                        error="流程未完成", finished_at=__import__("datetime").datetime.now().isoformat(timespec="seconds"))
        elif not task.get("duration_ms"):
            update_task(task_id, duration_ms=elapsed)
        await queue.put(None)
        await recorder
        await monitor.unsubscribe(thread_id, queue)
        reset_context(tokens)
        _running.pop(task_id, None)


async def run_research(task_id: str, thread_id: str, query: str) -> None:
    """首次启动：跑到人工审批节点或结束。"""
    await _drive_graph(task_id, thread_id, query)


async def resume_research(task_id: str, approved: bool, comment: str = "") -> bool:
    """从人工审批断点恢复。返回 False 表示任务不在等待审批状态。"""
    task = get_task(task_id)
    if not task or task.get("status") != "waiting_approval":
        logger.warning("任务 %s 不在等待审批状态，无法恢复", task_id)
        return False
    decision = {"approved": bool(approved), "comment": comment}
    task_obj = asyncio.create_task(
        _drive_graph(task_id, task["thread_id"], task["query"], decision=decision)
    )
    _running[task_id] = task_obj
    logger.info("任务 %s 已恢复，人工决定: %s", task_id, decision)
    return True


async def cancel_research(task_id: str) -> bool:
    """中止任务：运行中直接 cancel asyncio.Task；等待审批时直接标记取消。

    返回 False 表示任务不存在或已结束（success / failed / cancelled）。
    """
    task = get_task(task_id)
    if not task:
        logger.warning("任务 %s 不存在，无法中止", task_id)
        return False
    if task.get("status") not in ("running", "waiting_approval"):
        logger.warning("任务 %s 当前状态 %s，无法中止", task_id, task.get("status"))
        return False

    thread_id = task["thread_id"]
    import datetime as _dt
    # 先落库：_drive_graph 的 finally 看到非 running 状态就不会覆盖成 failed
    update_task(
        task_id,
        status="cancelled",
        current_step="已由用户中止",
        error="用户主动中止任务",
        finished_at=_dt.datetime.now().isoformat(timespec="seconds"),
    )
    await monitor.emit(
        "task_cancelled", "任务已被用户中止",
        {"task_id": task_id, "status": "cancelled"},
        thread_id=thread_id, task_id=task_id,
    )

    obj = _running.get(task_id)
    if obj is not None and not obj.done():
        obj.cancel()
        logger.info("任务 %s 的 asyncio.Task 已取消", task_id)
    return True


def submit(query: str, thread_id: str | None = None,
           force: bool = False) -> tuple[str, str, bool]:
    """创建任务。返回 (task_id, thread_id, from_cache)。

    force=True 时跳过语义缓存，强制走真实 Agent 链路。
    """
    task_id = f"task_{uuid.uuid4().hex[:12]}"
    thread_id = thread_id or f"thread_{uuid.uuid4().hex[:12]}"

    # 语义缓存短路：相似问题直接复用历史报告，秒级返回
    if not force:
        from .tools import report_cache
        hit = report_cache.find_similar(query)
        if hit:
            cache_key, cached_report, sim = hit
            path = Path(settings.reports_dir) / f"{task_id}.md"
            path.write_text(cached_report, encoding="utf-8")
            create_task(task_id, thread_id, query)
            update_task(
                task_id, status="success", progress=100,
                current_step=f"语义缓存命中（相似度 {sim:.0%}）",
                score=0, report_path=str(path), duration_ms=0,
                finished_at=datetime.now().isoformat(timespec="seconds"),
            )
            db.touch_report_cache(cache_key)
            db.record_event(task_id, thread_id, "cache_hit", "命中历史报告，跳过 Agent 链路",
                            {"similarity": round(sim, 3), "from_task": cache_key[:12]})
            logger.info("任务 %s 命中语义缓存（相似度 %.2f），已短路交付", task_id, sim)
            return task_id, thread_id, True

    create_task(task_id, thread_id, query)
    task = asyncio.create_task(run_research(task_id, thread_id, query))
    _running[task_id] = task
    return task_id, thread_id, False