"""LLM 封装：DeepSeek (OpenAI 兼容) + 结构化输出 + Token 埋点。"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from .config import settings
from .db import record_llm_call
from .monitor import monitor

logger = logging.getLogger(__name__)

_client: ChatOpenAI | None = None


def get_llm() -> ChatOpenAI:
    global _client
    if _client is None:
        _client = ChatOpenAI(
            model=settings.deepseek_model,
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            temperature=settings.llm_temperature,
            timeout=settings.llm_timeout,
            max_retries=1,
        )
    return _client


def _extract_json(text: str) -> Any:
    """从 LLM 回答中稳健提取 JSON，容忍围栏、前后解释文字、单引号等常见抖动。

    策略（逐级降级）：
    1) 原文直接 json.loads
    2) 去掉 ```json 围栏后再解析
    3) 用括号配对扫描找出最外层 [ ] 或 { }，截取后再解析
    """
    if not text or not text.strip():
        raise ValueError("LLM 未返回 JSON（空响应）")

    candidates: list[str] = []
    raw = text.strip()
    candidates.append(raw)

    # 去 markdown 围栏
    unfenced = re.sub(r"```(?:json|JSON)?\s*", "", raw).replace("```", "").strip()
    if unfenced != raw:
        candidates.append(unfenced)

    # 括号配对扫描：找到第一个 [ 或 {，配对其闭合位置
    for opener, closer in (("[", "]"), ("{", "}")):
        start = unfenced.find(opener)
        if start == -1:
            continue
        depth, in_str, escaped = 0, False, False
        for i in range(start, len(unfenced)):
            ch = unfenced[i]
            if in_str:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    candidates.append(unfenced[start:i + 1])
                    break

    last_error: Exception | None = None
    for cand in candidates:
        try:
            return json.loads(cand)
        except Exception as exc:
            last_error = exc
            # 容错：单引号 JSON 转成双引号再试
            try:
                return json.loads(cand.replace("'", '"'))
            except Exception:
                pass

    preview = raw[:200].replace("\n", " ")
    logger.warning("JSON 提取失败，原文前200字: %s", preview)
    raise ValueError(f"LLM 未返回有效 JSON: {preview}") from last_error


async def call_llm(
    system: str,
    user: str,
    node: str,
    task_id: str = "",
    expect_json: bool = False,
) -> Any:
    """统一 LLM 调用入口（真实 DeepSeek），自动记录 Token 与耗时。"""
    start = time.perf_counter()
    llm = get_llm()
    try:
        response = await llm.ainvoke([
            SystemMessage(content=system),
            HumanMessage(content=user),
        ])
        content = response.content if isinstance(response.content, str) else str(response.content)
        usage = getattr(response, "usage_metadata", None) or {}
        # DeepSeek 上下文硬盘缓存命中量：LangChain 把它放在 input_token_details 里；
        # 不同版本字段名可能不同，做兼容读取。前缀稳定时命中 token 不计费且加速明显。
        details = usage.get("input_token_details") or {}
        cache_hit = int(
            details.get("cache_read") or details.get("cache_hit")
            or getattr(response, "usage_metadata", {}).get("cache_hit_tokens", 0)
            or 0
        )
        record_llm_call(
            task_id, node, settings.deepseek_model,
            int(usage.get("input_tokens", 0)),
            int(usage.get("output_tokens", 0)),
            int((time.perf_counter() - start) * 1000),
            cache_hit_tokens=cache_hit,
        )
        if cache_hit:
            await monitor.emit("llm_cache_hit", f"{node} 命中 DeepSeek 前缀缓存 {cache_hit} tokens",
                               {"node": node, "cache_hit_tokens": cache_hit})
        return _extract_json(content) if expect_json else content
    except Exception as exc:
        logger.error("LLM 调用失败 (%s): %s", node, exc)
        await monitor.emit("llm_error", f"{node} LLM 调用失败: {exc}", {"node": node})
        raise
