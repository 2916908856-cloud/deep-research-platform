"""LangGraph 状态定义。

借鉴 yyw1122/Deep-Research-Agent 的 GraphState，但精简掉用户介入等
在生产 demo 中很少用的字段，保留「反思闭环」所需的核心字段。
"""
from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langgraph.graph import add_messages
from langchain_core.messages import AnyMessage


class ResearchState(TypedDict, total=False):
    # ---- 输入 ----
    query: str
    task_id: str
    thread_id: str

    # ---- 规划 ----
    todo_list: list[dict[str, Any]]       # [{id, title, keywords[], rationale}]

    # ---- 搜索 ----
    search_results: list[dict[str, Any]]  # [{title, url, content, score, todo_id}]
    search_round: int                     # 第几轮搜索（反思后会递增）

    # ---- 写作 / 反思 ----
    draft: str                            # Markdown 初稿
    feedback: str                         # Reviewer 的修改意见
    score: float                          # Reviewer 打分 0-100
    passed: bool                          # 是否通过审核
    revision_number: int                  # 已修改次数（防死循环）
    best_draft: str  # 历史最高分报告
    best_score: float  # 历史最高分

    # ---- 人在回路 ----
    human_approved: bool                     # 人工是否批准交付
    human_comment: str                       # 人工审批意见

    # ---- 进度 / 消息 ----
    progress: int                         # 0-100
    current_step: str
    messages: Annotated[list[AnyMessage], add_messages]
    events: list[dict[str, Any]]          # 结构化事件，供前端时间线展示

    # ---- 输出 ----
    report: str                           # 最终 Markdown
    report_path: str                      # 落盘路径
    error: str | None