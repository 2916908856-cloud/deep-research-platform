"""Writer 节点：把搜索结果整理成带引用编号的 Markdown 报告。

引用（Citation）思路借鉴 gpt-researcher：每段关键结论后用 [n] 标注，
文末给出参考来源列表，保证「有出处、可追溯」。
"""
from __future__ import annotations

import logging

from ..config import settings
from ..llm import call_llm
from ..monitor import monitor
from ..state import ResearchState

logger = logging.getLogger(__name__)

SYSTEM = """你是一名资深行业分析师。基于提供的资料撰写一份结构化中文研究报告。
要求：
1. 使用 Markdown，包含：标题、执行摘要、关键发现、分项分析、风险与不确定性、结论建议、参考来源
2. 每个关键事实后必须标注引用编号如 [1]，编号对应资料列表序号
3. 数字只能来自资料；资料中确实没有的数据，明确写"该数据暂无公开披露"，
   并列出你已检索的方向。禁止编造，但也禁止用空泛的"资料不足"一句话带过。

4. 语言精炼，多用表格对比
只输出 Markdown 正文。"""


def _format_sources(results: list[dict]) -> str:
    lines = []
    for i, r in enumerate(results[:20], 1):
        lines.append(
            f"[{i}] 标题：{r.get('title', '')}\n"
            f"    URL：{r.get('url', '')}\n"
            f"    内容：{r.get('content', '')[:600]}"
        )
    return "\n".join(lines)


async def writer_node(state: ResearchState) -> dict:
    task_id = state.get("task_id", "")
    query = state.get("query", "")
    results = state.get("search_results") or []
    feedback = state.get("feedback", "")
    revision = state.get("revision_number", 0)

    await monitor.emit("node_start", "Writer 正在生成报告草稿",
                       {"node": "writer", "revision": revision})

    prev_draft = state.get("draft", "")  # 上一版报告（首轮为空）

    extra = ""
    if feedback:
        extra = (
            f"\n\n=== 审核意见（逐条落实，保留上一版优点，不要推倒重写）===\n"
            f"{feedback}"
        )
        if prev_draft:
            extra += f"\n\n上一版报告：\n{prev_draft[:3000]}"
    draft = await call_llm(
        SYSTEM,
        f"研究问题：{query}\n\n资料列表：\n{_format_sources(results)}\n\n{extra}",
        node="writer", task_id=task_id,
    )

    await monitor.emit("node_end", f"报告草稿已生成（{len(draft)} 字符）",
                       {"node": "writer", "length": len(draft)})
    await monitor.emit("progress", "", {"progress": 70, "step": "Writer 已完成初稿"})

    return {
        "draft": draft,
        "progress": 70,
        "current_step": "Writer 已生成报告初稿",
        "events": [{"node": "writer", "event": "draft_ready", "payload": {"length": len(draft)}}],
    }