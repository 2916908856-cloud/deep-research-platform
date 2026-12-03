"""报告级语义缓存：相似问题直接复用历史报告，跳过整条 Agent 链路。

思路来自 AbhiGupta1310/Deep-Research-AI-Agent 的 Redis + embedding 语义缓存，
但这里用零依赖的字符 2-gram Jaccard + SequenceMatcher，避免引入 embedding API 和 Redis。
中文场景下字符 n-gram 对「同义改写」不如 embedding 强，阈值默认 0.70：
命中「完全相同 / 标点差异 / 简称替换 / 加语气词」等改写；
挡住「同主题不同角度」(0.667) 与「不同主体」(0.571) 的误命中——
后者若放行会让用户搜特斯拉却拿到比亚迪的报告，比多跑一次调研严重得多。
"""
from __future__ import annotations

import hashlib
import logging
import re
from difflib import SequenceMatcher

from .. import db
from ..config import settings

logger = logging.getLogger(__name__)

_STOP = re.compile(r"[\s，。！？、；：\"'“”‘’（）()《》\[\]【】·\-—_]")


def _normalize(text: str) -> str:
    return _STOP.sub("", text.lower())


def _ngrams(text: str, n: int = 2) -> set[str]:
    if len(text) < n:
        return {text} if text else set()
    return {text[i:i + n] for i in range(len(text) - n + 1)}


def similarity(a: str, b: str) -> float:
    """混合相似度：字符 2-gram Jaccard + SequenceMatcher 取较大值。

    2-gram 容忍词序改写，SequenceMatcher 对完整改写更鲁棒。
    实测：完全相同/标点差异 1.0、简称替换 0.842、加语气词 0.70、
    词序调整 0.688、同主题不同角度 0.667、不同主体 0.571、无关主题 0.0；
    默认阈值 0.70 命中前四类，把危险区（≤0.667）挡在门外。
    """
    na, nb = _normalize(a), _normalize(b)
    if not na or not nb:
        return 0.0
    ga, gb = _ngrams(na), _ngrams(nb)
    jaccard = len(ga & gb) / len(ga | gb) if ga and gb else 0.0
    return max(jaccard, SequenceMatcher(None, na, nb).ratio())


def query_hash(query: str) -> str:
    return hashlib.md5(_normalize(query).encode("utf-8")).hexdigest()


def find_similar(query: str) -> tuple[str, str, float] | None:
    """返回 (query_hash, report, similarity)，未命中返回 None。"""
    if not settings.report_cache_enabled:
        return None
    best: tuple[str, str, float] | None = None
    for item in db.get_report_cache():
        sim = similarity(query, item["query"])
        if sim >= settings.report_cache_threshold and (best is None or sim > best[2]):
            best = (item["query_hash"], item["report"], sim)
    return best


def save(query: str, task_id: str, score: float, report: str) -> None:
    if not settings.report_cache_enabled or not report.strip():
        return
    db.save_report_cache(query_hash(query), query, task_id, score, report)
