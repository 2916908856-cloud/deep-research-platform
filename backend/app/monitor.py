"""实时事件总线：单例 Monitor + WebSocket 定向推送。

综合两个项目的做法：
- 协议格式沿用 w-221/DeepResearchBot 的 {type, event, message, data, timestamp}
- 但用 asyncio.Queue 做广播总线，比它的 run_coroutine_threadsafe 更简洁可靠
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

from .context import get_thread_id, get_task_id


class Monitor:
    def __init__(self) -> None:
        # thread_id -> set(queue)；一个会话可能有多个前端连接（面板 + 看板）
        self._subscribers: dict[str, set[asyncio.Queue]] = {}
        self._lock = asyncio.Lock()

    async def subscribe(self, thread_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        async with self._lock:
            self._subscribers.setdefault(thread_id, set()).add(q)
        return q

    async def unsubscribe(self, thread_id: str, q: asyncio.Queue) -> None:
        async with self._lock:
            subs = self._subscribers.get(thread_id)
            if subs and q in subs:
                subs.discard(q)
            if subs is not None and not subs:
                self._subscribers.pop(thread_id, None)

    async def emit(
        self,
        event: str,
        message: str,
        data: dict[str, Any] | None = None,
        thread_id: str | None = None,
        task_id: str | None = None,
    ) -> None:
        payload = {
            "type": "monitor_event",
            "event": event,
            "message": message,
            "data": data or {},
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "thread_id": thread_id or get_thread_id(),
            "task_id": task_id or get_task_id(),
        }
        # 同时记录到数据中台（在 db.py 中监听，这里只广播）
        async with self._lock:
            queues = list(self._subscribers.get(payload["thread_id"], set()))
        for q in queues:
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    def emit_sync(self, event: str, message: str, data: dict[str, Any] | None = None) -> None:
        """供同步工具（如 Tavily SDK）调用：把事件投递到后台事件循环。"""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self.emit(event, message, data))


monitor = Monitor()