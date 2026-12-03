"""搜索工具：Tavily 真实搜索。

必须先配置 TAVILY_API_KEY，否则抛出明确错误（不再有离线兜底）。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from ..config import settings
from ..db import record_search_call
from ..monitor import monitor
from .cache import search_cache

logger = logging.getLogger(__name__)

async def search(keyword: str, task_id: str = "", max_results: int | None = None) -> list[dict[str, str]]:
    """执行一次搜索。返回 [{title, url, content}]。"""
    max_results = max_results or settings.max_results_per_query
    key = search_cache.make_key("search", keyword, str(max_results))
    cached = search_cache.get(key)
    if cached is not None:
        record_search_call(task_id, "searcher", keyword, len(cached), 0, cache_hit=True)
        await monitor.emit("tool_cache_hit", f"缓存命中: {keyword}",
                           {"keyword": keyword, "count": len(cached)})
        return cached

    start = time.perf_counter()
    await monitor.emit("tool_start", f"搜索: {keyword}", {"keyword": keyword})

    if not settings.has_tavily:
        raise RuntimeError(
            "未配置 TAVILY_API_KEY：搜索必须接真实数据源。"
            "请在 backend/.env 中填入 TAVILY_API_KEY 后重启服务。"
        )

    results: list[dict[str, str]] = []
    try:
        from tavily import TavilyClient
        client = TavilyClient(api_key=settings.tavily_api_key)
        resp = await asyncio.to_thread(
            client.search, keyword,
            max_results=max_results,
            search_depth="basic",
        )
        for item in resp.get("results", []):
            results.append({
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "content": (item.get("content") or "")[:1200],
            })
    except Exception as exc:
        logger.error("Tavily 搜索失败: %s", exc)
        await monitor.emit("tool_error", f"搜索失败: {exc}", {"keyword": keyword})
        raise  # 真实模式：搜索失败不静默吞掉，让任务明确失败

    latency = int((time.perf_counter() - start) * 1000)
    record_search_call(task_id, "searcher", keyword, len(results), latency, cache_hit=False)
    search_cache.set(key, results)
    await monitor.emit("tool_end", f"搜索完成: {keyword}",
                       {"keyword": keyword, "count": len(results), "latency_ms": latency})
    return results


def dedupe(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 URL 去重（项目1 SearcherAgent 的做法）。"""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for r in results:
        url = r.get("url", "")
        if url and url not in seen:
            seen.add(url)
            out.append(r)
    return out