"""API 请求 / 响应模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ResearchRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=1000, description="调研问题")
    thread_id: str | None = Field(default=None, description="会话线程 ID，不传则新建")
    force: bool = Field(default=False, description="true 时跳过语义缓存，强制重新调研")


class ApprovalRequest(BaseModel):
    approved: bool = Field(..., description="是否批准交付")
    comment: str = Field(default="", description="审批意见（打回时会传给 Writer）")


class ResearchAccepted(BaseModel):
    task_id: str
    thread_id: str
    status: str = "running"
    from_cache: bool = False


class TaskStatus(BaseModel):
    task_id: str
    thread_id: str
    query: str
    status: str
    progress: int = 0
    current_step: str = ""
    created_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None
    revision_count: int = 0
    report: str | None = None
    report_path: str | None = None
    error: str | None = None
    score: float | None = None


class MonitorEvent(BaseModel):
    """WebSocket 推送给前端的事件，协议来自 w-221/DeepResearchBot 的 monitor。"""
    type: str = "monitor_event"
    event: str                      # node_start | node_end | tool_start | task_result | error
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: str
    thread_id: str | None = None


class OverviewStats(BaseModel):
    total_tasks: int = 0
    success_tasks: int = 0
    failed_tasks: int = 0
    avg_duration_ms: int = 0
    total_tokens: int = 0
    total_search_calls: int = 0
    cache_hit_rate: float = 0.0
    avg_revisions: float = 0.0


class NodeCost(BaseModel):
    node: str
    calls: int = 0
    avg_latency_ms: int = 0
    total_tokens: int = 0
    total_cost_estimate: float = 0.0