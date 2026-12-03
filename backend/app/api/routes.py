"""REST + WebSocket 路由。"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .. import db
from ..config import settings
from ..monitor import monitor
from ..schemas import ApprovalRequest, ResearchAccepted, ResearchRequest, TaskStatus
from ..service import cancel_research, resume_research, submit

router = APIRouter(prefix="/api", tags=["research"])


@router.post("/research", response_model=ResearchAccepted)
async def create_research(req: ResearchRequest):
    # force=true 跳过语义缓存，强制走真实 Agent（同一问题重新调研）
    task_id, thread_id, from_cache = submit(req.query, req.thread_id, force=req.force)
    return ResearchAccepted(task_id=task_id, thread_id=thread_id,
                            status="success" if from_cache else "running",
                            from_cache=from_cache)


@router.get("/research/{task_id}", response_model=TaskStatus)
async def get_research(task_id: str):
    task = db.get_task(task_id)
    if not task:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="任务不存在")
    report = None
    if task.get("report_path") and Path(task["report_path"]).exists():
        report = Path(task["report_path"]).read_text(encoding="utf-8")
    return TaskStatus(
        task_id=task["task_id"], thread_id=task["thread_id"], query=task["query"],
        status=task["status"], progress=task.get("progress", 0),
        current_step=task.get("current_step", ""),
        created_at=task.get("created_at"), finished_at=task.get("finished_at"),
        duration_ms=task.get("duration_ms"),
        revision_count=task.get("revision_count", 0),
        report=report, report_path=task.get("report_path"), error=task.get("error"),
        score=task.get("score"),
    )


@router.post("/research/{task_id}/approve")
async def approve_research(task_id: str, req: ApprovalRequest):
    """人在回路：批准或打回等待审批的任务。"""
    from fastapi import HTTPException
    accepted = await resume_research(task_id, req.approved, req.comment)
    if not accepted:
        raise HTTPException(status_code=409, detail="任务不存在或不在等待审批状态")
    return {"task_id": task_id, "status": "resuming", "approved": req.approved}


@router.post("/research/{task_id}/cancel")
async def cancel_research_endpoint(task_id: str):
    """中止任务：运行中的任务会被取消，等待审批的任务直接标记为已取消。"""
    from fastapi import HTTPException
    accepted = await cancel_research(task_id)
    if not accepted:
        raise HTTPException(status_code=409, detail="任务不存在或已结束，无法中止")
    return {"task_id": task_id, "status": "cancelled"}


@router.get("/tasks")
async def list_tasks(limit: int = 50):
    return {"tasks": db.list_tasks(limit)}


@router.get("/events/{task_id}")
async def get_events(task_id: str):
    return {"events": db.get_events(task_id)}


@router.get("/stats/overview")
async def stats_overview():
    return db.overview()


@router.get("/stats/nodes")
async def stats_nodes():
    return {"nodes": db.node_costs()}


@router.get("/stats/trend")
async def stats_trend():
    return {"trend": db.daily_trend()}


@router.get("/stats/cache")
async def stats_cache():
    """缓存观测：报告级语义缓存命中 + DeepSeek 前缀缓存 token。"""
    return db.report_cache_stats()


@router.get("/health")
async def health():
    return {"status": "ok", "llm": settings.deepseek_model, "tavily": settings.has_tavily}


@router.websocket("/ws/{thread_id}")
async def websocket_endpoint(ws: WebSocket, thread_id: str):
    """WebSocket 实时状态推送 —— 来自 w-221/DeepResearchBot 的设计。"""
    await ws.accept()
    queue = await monitor.subscribe(thread_id)
    try:
        await ws.send_json({
            "type": "connected", "thread_id": thread_id,
            "message": "已连接到 Agent 事件流",
        })
        while True:
            event = await queue.get()
            if event is None:
                break
            await ws.send_json(event)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        await monitor.unsubscribe(thread_id, queue)