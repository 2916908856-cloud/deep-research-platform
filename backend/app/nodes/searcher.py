"""Searcher 节点：并行执行 TODO 中的关键词搜索，去重后写入 state。"""
from __future__ import annotations

import asyncio
import logging

from ..monitor import monitor
from ..state import ResearchState
from ..tools.search import dedupe, search

logger = logging.getLogger(__name__)


async def searcher_node(state: ResearchState) -> dict:
    task_id = state.get("task_id", "")
    round_no = state.get("search_round", 0) + 1
    feedback = state.get("feedback", "")

    await monitor.emit("node_start", f"Searcher 开始第 {round_no} 轮搜索",
                       {"node": "searcher", "round": round_no, "feedback": feedback})

    todo_list: list[dict] = state.get("todo_list", [])
    # 反思阶段：Reviewer 可能指出缺口，针对缺口补搜
    if feedback and round_no > 1:
        keywords = [state.get("query", ""), f"{state.get('query', '')} 销量 产能 数据 2025"]
    else:
        keywords = [kw for item in todo_list for kw in item.get("keywords", [])]

    # 并行搜索 —— 项目1的性能优化点
    batches = await asyncio.gather(
        *[search(kw, task_id=task_id) for kw in keywords],
        return_exceptions=True,
    )

    collected: list[dict] = []
    errors: list[str] = []
    for kw, batch in zip(keywords, batches):
        if isinstance(batch, Exception):
            logger.warning("关键词 %s 搜索失败: %s", kw, batch)
            errors.append(f"{kw}: {batch}")
            continue
        for item in batch:
            item = dict(item)
            item["todo_id"] = kw
            collected.append(item)

    # 真实模式：全部搜索失败时不能拿空资料继续写报告，必须明确失败
    if not collected:
        reason = "；".join(errors[:3]) or "所有关键词均无返回结果"
        raise RuntimeError(f"Searcher 未获取到任何资料，任务终止。原因：{reason}")

    new_results = dedupe(collected)
    # 与上一轮结果合并去重（反思闭环中不能丢掉已有资料）
    merged = dedupe([*(state.get("search_results") or []), *new_results])

    await monitor.emit("node_end", f"搜索完成，累计 {len(merged)} 条有效资料",
                       {"node": "searcher", "new": len(new_results), "total": len(merged)})
    await monitor.emit("progress", "", {"progress": 45, "step": f"搜索完成({len(merged)}条)"})

    return {
        "search_results": merged,
        "search_round": round_no,
        "progress": 45,
        "current_step": f"Searcher 完成第 {round_no} 轮搜索",
        "events": [{"node": "searcher", "event": "search_done",
                    "payload": {"count": len(merged), "round": round_no}}],
    }