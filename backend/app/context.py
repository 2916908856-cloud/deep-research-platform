"""ContextVars 协程级会话隔离。

直接复用 w-221/DeepResearchBot 的设计思路：FastAPI 异步并发下所有协程
跑在同一线程，全局变量会串台，ContextVar 能保证每个 ask 链路独立。
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Optional

_thread_id_ctx: ContextVar[Optional[str]] = ContextVar("thread_id", default=None)
_task_id_ctx: ContextVar[Optional[str]] = ContextVar("task_id", default=None)


def set_context(thread_id: str, task_id: str) -> tuple:
    t1 = _thread_id_ctx.set(thread_id)
    t2 = _task_id_ctx.set(task_id)
    return t1, t2


def reset_context(tokens: tuple) -> None:
    t1, t2 = tokens
    _thread_id_ctx.reset(t1)
    _task_id_ctx.reset(t2)


def get_thread_id() -> Optional[str]:
    return _thread_id_ctx.get()


def get_task_id() -> Optional[str]:
    return _task_id_ctx.get()
