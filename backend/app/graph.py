"""LangGraph 工作流编排。

流程：planner → searcher → writer → reviewer
                 ↑                      │
                 └────── 不通过 ────────┘   （最多 MAX_REVISIONS 次）

路由函数与状态设计来自 yyw1122/Deep-Research-Agent，
并加上 revision_number 上限防止开放世界任务陷入无限循环。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Literal

from langgraph.graph import END, StateGraph
from langgraph.types import interrupt
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from .config import settings
from .db import update_task
from .monitor import monitor
from .nodes.planner import planner_node
from .nodes.reviewer import reviewer_node
from .nodes.searcher import searcher_node
from .nodes.writer import writer_node
from .state import ResearchState

logger = logging.getLogger(__name__)
import re
from . import db


async def finalize_node(state: ResearchState) -> dict:
    """收尾节点：选「最佳稿」落盘 + 按真实结果写状态。"""
    from pathlib import Path

    task_id = state.get("task_id", "")
    query = state.get("query", "")

    # 1) 从历史草稿里挑分数最高的那版（避免交付"越改越差"的最后一稿）
    history = state.get("draft_history") or []
    best = max(history, key=lambda x: x.get("score", 0)) if history else None

    draft = (
        (best or {}).get("draft")
        or state.get("best_draft")
        or state.get("draft")
        or "# 报告生成失败\n"
    )
    score = (best or {}).get("score") or state.get("score", 0) or 0

    # 2) 状态不再一律 success
    passed = bool(state.get("passed"))
    hit_limit = state.get("revision_number", 0) >= settings.max_revisions
    status = "success" if passed else ("max_revisions" if hit_limit else "failed")

    path = Path(settings.reports_dir) / f"{task_id}.md"
    path.write_text(draft, encoding="utf-8")

    # 只有成功交付的报告才进语义缓存，避免把失败稿复用到后续任务
    if status == "success" and draft.strip():
        try:
            from .tools.report_cache import save as save_report
            save_report(query, task_id, score, draft)
        except Exception as exc:
            logger.warning("报告缓存写入失败（不影响交付）: %s", exc)

    # 收尾时提炼用户偏好：只看 query（用户自己的话），同 session 出现 2 次以上才落库
    uid, sid = "default", state.get("thread_id", "")
    if re.search(r"量化|具体数字|数据支撑|别空话", query):
        db.observe_preference(uid, sid, "report_style", "结论要有量化数据，少定性描述")
    if re.search(r"简短|精简|不要太长|控制篇幅", query):
        db.observe_preference(uid, sid, "length", "报告精简，控制在 5 段内")


    update_task(
        task_id,
        status=status,
        finished_at=datetime.now().isoformat(timespec="seconds"),
        revision_count=state.get("revision_number", 0),
        score=score,
        report_path=str(path),
    )

    await monitor.emit("task_result", f"研究报告已生成（{status}）", {
        "task_id": task_id,
        "report_path": str(path),
        "score": score,
        "revision_count": state.get("revision_number", 0),
        "status": status,
    })
    await monitor.emit("progress", "", {"progress": 100, "step": "完成"})

    return {
        "report": draft,
        "report_path": str(path),
        "progress": 100,
        "current_step": f"研究完成（{status}）",
    }
async def human_gate_node(state: ResearchState) -> dict:
    """人在回路节点：审核通过后暂停，等待人工批准或打回。

    interrupt() 会把当前图状态存进 checkpointer，然后挂起；
    外部用 Command(resume=...) 恢复时，节点从这里继续执行。
    """
    from pathlib import Path

    score = state.get("score", 0)
    draft = state.get("best_draft") or state.get("draft") or ""
    task_id = state.get("task_id", "")

    # 审批暂停前先把草稿与分数落库，否则前端只能看到空任务、无法读完报告再决策。
    # 批准后的 finalize 会用 best_draft 覆盖同一文件，内容一致。
    if task_id:
        draft_path = Path(settings.reports_dir) / f"{task_id}.md"
        draft_path.write_text(draft, encoding="utf-8")
        update_task(
            task_id,
            score=score,
            report_path=str(draft_path),
            revision_count=state.get("revision_number", 0),
        )

    await monitor.emit("human_gate", "报告已通过审核，等待人工确认", {
        "node": "human_gate", "score": score, "preview": draft[:300],
    })
    decision = interrupt({
        "type": "human_approval",
        "task_id": state.get("task_id", ""),
        "score": score,
        "question": "报告已就绪，是否批准交付？",
    })
    if isinstance(decision, dict):
        approved = bool(decision.get("approved", True))
        comment = str(decision.get("comment", ""))
    else:
        approved, comment = bool(decision), ""

    await monitor.emit("human_decision", f"人工{'批准' if approved else '打回'}了报告", {
        "node": "human_gate", "approved": approved, "comment": comment,
    })
    return {
        "human_approved": approved,
        "human_comment": comment,
        # 人工打回也计入修订次数，避免无限"批准/打回"循环
        "revision_number": state.get("revision_number", 0) + (0 if approved else 1),
        "current_step": "人工审批：" + ("通过" if approved else "打回重写"),
    }


def route_after_review(state: ResearchState) -> Literal["searcher", "human_gate", "finalize"]:
    """核心路由：防死循环 + 通过判定。

    通过 → human_gate（人在回路）；打回 → searcher；达到上限 → 直接 finalize 兜底。
    """
    if state.get("revision_number", 0) >= settings.max_revisions:
        logger.info("达到最大修订次数 %d，交由人工裁决", settings.max_revisions)
        return "human_gate"
    if state.get("passed"):
        return "human_gate"
    if state.get("last_score") is not None and state.get("last_score") <= state.get("score", 0):
        return "human_gate"

    return "searcher"


def route_after_human(state: ResearchState) -> Literal["finalize", "searcher"]:
    """人工决策路由：批准 → 交付；打回 → 重新搜索补充。"""
    if state.get("human_approved", True):
        return "finalize"
    return "searcher"


def build_graph():
    workflow = StateGraph(ResearchState)
    workflow.add_node("planner", planner_node)
    workflow.add_node("searcher", searcher_node)
    workflow.add_node("writer", writer_node)
    workflow.add_node("reviewer", reviewer_node)
    workflow.add_node("human_gate", human_gate_node)
    workflow.add_node("finalize", finalize_node)

    workflow.set_entry_point("planner")
    workflow.add_edge("planner", "searcher")
    workflow.add_edge("searcher", "writer")
    workflow.add_edge("writer", "reviewer")
    workflow.add_conditional_edges(
        "reviewer",
        route_after_review,
        {"searcher": "searcher", "human_gate": "human_gate", "finalize": "finalize"},
    )
    workflow.add_conditional_edges(
        "human_gate",
        route_after_human,
        {"finalize": "finalize", "searcher": "searcher"},
    )
    workflow.add_edge("finalize", END)
    return workflow.compile(checkpointer=_saver)


# 持久化 checkpointer：中断状态写进 SQLite，服务重启后仍能恢复。
# aiosqlite 连接需异步创建并保持存活，故 get_graph 改为 async。
_saver: AsyncSqliteSaver | None = None
_graph = None


async def init_checkpointer() -> None:
    global _saver
    if _saver is not None:
        return
    import aiosqlite
    from pathlib import Path

    ckpt_path = Path(settings.db_path).parent / "checkpoints.db"
    ckpt_path.parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(str(ckpt_path))
    saver = AsyncSqliteSaver(conn)
    await saver.setup()  # 建 checkpoint 表
    _saver = saver
    logger.info("checkpointer -> %s", ckpt_path)


async def get_graph():
    global _graph
    if _graph is None:
        await init_checkpointer()
        _graph = build_graph()
    return _graph