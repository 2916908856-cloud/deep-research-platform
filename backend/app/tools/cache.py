"""搜索缓存：进程内 LRU + TTL，借鉴 yyw1122 的 Redis 缓存思路但零外部依赖。

生产环境可把 SimpleCache 替换成 RedisCache（接口一致），见 README。
"""
from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from typing import Any

from ..config import settings


class SimpleCache:
    def __init__(self, ttl: int, max_size: int = 512) -> None:
        self.ttl = ttl
        self.max_size = max_size
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    @staticmethod
    def make_key(*parts: str) -> str:
        return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()

    def get(self, key: str) -> Any | None:
        if not settings.cache_enabled:
            return None
        item = self._data.get(key)
        if not item:
            return None
        ts, value = item
        if time.time() - ts > self.ttl:
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return value

    def set(self, key: str, value: Any) -> None:
        if not settings.cache_enabled:
            return
        self._data[key] = (time.time(), value)
        self._data.move_to_end(key)
        while len(self._data) > self.max_size:
            self._data.popitem(last=False)

    def clear(self) -> None:
        self._data.clear()


search_cache = SimpleCache(ttl=settings.cache_ttl_seconds)