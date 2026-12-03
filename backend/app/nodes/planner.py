"""Planner 节点：把用户问题拆成可执行的 TODO 列表。"""
from __future__ import annotations

import json
import logging
from .. import db

from ..config import settings
from ..llm import call_llm
from ..monitor import monitor
from ..state import ResearchState

logger = logging.getLogger(__name__)

SYSTEM = """你是一个资深研究项目经理。把用户的研究问题拆解成 3-5 个可独立搜索的子任务。
每个子任务必须满足：
- title：具体到可验证的命题，不要"现状分析"这种空标题
- keywords：2-3 个搜索词，每个词必须包含【主体 + 维度 + 时间或范围】，
  例如"比亚迪 2025 海外销量"而不是"比亚迪 出海"
- rationale：一句话说明这个子任务为什么能回答原问题

覆盖维度要互斥（不要两个子任务搜同样的东西），优先覆盖：数据事实、关键驱动、竞争格局、趋势判断。
只输出 JSON 数组，格式：
[
  {"id": 1, "title": "子任务标题", "keywords": ["关键词1", "关键词2"], "rationale": "为什么查这个"}
]
不要输出任何解释性文字。"""



async def planner_node(state: ResearchState) -> dict:
    task_id = state.get("task_id", "")
    await monitor.emit("node_start", "Planner 正在拆解研究任务",
                       {"node": "planner", "query": state.get("query", "")})

    system = SYSTEM  # 局部变量，从常量拷贝一份
    prefs = db.get_memories("default", state.get("thread_id", ""))
    if prefs:
        lines = "；".join(f"{k}: {v}" for k, v in prefs.items())
        system += f"\n用户长期偏好：{lines}"
    user_prompt = (
        f"研究问题：{state.get('query', '')}\n"
        f"请拆解为最多 {settings.max_todo_items} 个子任务。"
    )
    # LLM 偶发返回非 JSON（尤其 DeepSeek），重试一次再放弃
    raw = None
    for attempt in range(2):
        try:
            raw = await call_llm(
                system, user_prompt,
                node="planner", task_id=task_id, expect_json=True,
            )
            break
        except Exception as exc:
            logger.warning("planner 第 %d 次 JSON 解析失败: %s", attempt + 1, exc)
            if attempt == 1:
                raise
            await monitor.emit("retry", "Planner 返回格式异常，自动重试一次", {"node": "planner"})

    todo_list = raw if isinstance(raw, list) else []
    todo_list = todo_list[: settings.max_todo_items]
    if not todo_list:
        raise ValueError("Planner 未生成有效的任务拆解，请检查 LLM 返回格式")

    for i, item in enumerate(todo_list, 1):
        item.setdefault("id", i)
        item.setdefault("keywords", [state.get("query", "")])

    logger.info("规划完成: %d 个子任务", len(todo_list))
    await monitor.emit("node_end", f"规划完成，共 {len(todo_list)} 个子任务",
                       {"node": "planner", "todo_list": todo_list})
    await monitor.emit("progress", "", {"progress": 15, "step": "规划完成"})

    return {
        "todo_list": todo_list,
        "progress": 15,
        "current_step": "Planner 已生成研究计划",
        "events": [{"node": "planner", "event": "plan_ready", "payload": todo_list}],
    }