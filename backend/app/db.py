"""数据中台存储层：用 SQLite 记录任务、节点耗时、Token 消耗、缓存命中。

这是原两个开源项目没有的部分 —— 面试时可打开看板讲：
「我发现 Searcher 节点占了 68% 的 Token 成本，所以给它加了缓存 + 结果去重。」
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from typing import Any

from .config import settings

_write_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id        TEXT PRIMARY KEY,
    thread_id      TEXT NOT NULL,
    query          TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'running',
    progress       INTEGER DEFAULT 0,
    current_step   TEXT DEFAULT '',
    created_at     TEXT NOT NULL,
    finished_at    TEXT,
    duration_ms    INTEGER,
    revision_count INTEGER DEFAULT 0,
    score          REAL,
    report_path    TEXT,
    error          TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    TEXT NOT NULL,
    thread_id  TEXT,
    event      TEXT NOT NULL,
    message    TEXT,
    data_json  TEXT,
    timestamp  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id);

CREATE TABLE IF NOT EXISTS llm_calls (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id      TEXT NOT NULL,
    node         TEXT NOT NULL,
    model        TEXT NOT NULL,
    prompt_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    latency_ms   INTEGER DEFAULT 0,
    timestamp    TEXT NOT NULL,
    cache_hit_tokens INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_llm_node ON llm_calls(node);

CREATE TABLE IF NOT EXISTS report_cache (
    query_hash TEXT PRIMARY KEY,
    query      TEXT NOT NULL,
    task_id    TEXT NOT NULL,
    score      REAL,
    report     TEXT NOT NULL,
    hits       INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS search_calls (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id      TEXT NOT NULL,
    node         TEXT NOT NULL,
    keyword      TEXT,
    result_count INTEGER DEFAULT 0,
    latency_ms   INTEGER DEFAULT 0,
    cache_hit    INTEGER DEFAULT 0,
    timestamp    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memories (
    user_id    TEXT NOT NULL,
    session_id TEXT NOT NULL,
    key        TEXT NOT NULL,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, session_id, key)
);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.db_path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    settings.ensure_dirs()
    with _write_lock, _connect() as conn:
        conn.executescript(SCHEMA)
        # 增量迁移：老库没有 cache_hit_tokens 列时补上
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(llm_calls)")}
        if "cache_hit_tokens" not in cols:
            conn.execute("ALTER TABLE llm_calls ADD COLUMN cache_hit_tokens INTEGER DEFAULT 0")


def _execute(sql: str, params: tuple = ()) -> None:
    with _write_lock, _connect() as conn:
        conn.execute(sql, params)


# ---------------- 任务 ----------------
def create_task(task_id: str, thread_id: str, query: str) -> None:
    _execute(
        "INSERT OR REPLACE INTO tasks(task_id,thread_id,query,status,progress,current_step,created_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (task_id, thread_id, query, "running", 0, "初始化", _now()),
    )


def update_task(task_id: str, **fields: Any) -> None:
    if not fields:
        return
    allowed = {
        "status", "progress", "current_step", "finished_at", "duration_ms",
        "revision_count", "score", "report_path", "error",
    }
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k}=?")
            vals.append(v)
    if not sets:
        return
    vals.append(task_id)
    _execute(f"UPDATE tasks SET {','.join(sets)} WHERE task_id=?", tuple(vals))


def get_task(task_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
    return dict(row) if row else None


def list_tasks(limit: int = 50) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------- 事件 ----------------
def record_event(task_id: str, thread_id: str, event: str, message: str,
                 data: dict[str, Any] | None = None) -> None:
    _execute(
        "INSERT INTO events(task_id,thread_id,event,message,data_json,timestamp) VALUES(?,?,?,?,?,?)",
        (task_id, thread_id, event, message,
         json.dumps(data or {}, ensure_ascii=False), _now()),
    )


def get_events(task_id: str) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM events WHERE task_id=? ORDER BY id ASC", (task_id,)
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["data"] = json.loads(d.pop("data_json") or "{}")
        out.append(d)
    return out


# ---------------- LLM / 搜索 埋点 ----------------
def record_llm_call(task_id: str, node: str, model: str,
                    prompt_tokens: int, completion_tokens: int, latency_ms: int,
                    cache_hit_tokens: int = 0) -> None:
    _execute(
        "INSERT INTO llm_calls(task_id,node,model,prompt_tokens,completion_tokens,latency_ms,timestamp,cache_hit_tokens) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (task_id, node, model, prompt_tokens, completion_tokens, latency_ms, _now(), cache_hit_tokens),
    )


def record_search_call(task_id: str, node: str, keyword: str,
                       result_count: int, latency_ms: int, cache_hit: bool = False) -> None:
    _execute(
        "INSERT INTO search_calls(task_id,node,keyword,result_count,latency_ms,cache_hit,timestamp) "
        "VALUES(?,?,?,?,?,?,?)",
        (task_id, node, keyword, result_count, latency_ms, int(cache_hit), _now()),
    )


# ---------------- 报告语义缓存 ----------------
def save_report_cache(query_hash: str, query: str, task_id: str,
                      score: float, report: str) -> None:
    _execute(
        "INSERT OR REPLACE INTO report_cache(query_hash,query,task_id,score,report,hits,created_at) "
        "VALUES(?,?,?,?,?,0,?)",
        (query_hash, query, task_id, score, report, _now()),
    )
    # 控制缓存规模：只保留最近 N 条
    with _write_lock, _connect() as conn:
        conn.execute(
            "DELETE FROM report_cache WHERE query_hash NOT IN "
            "(SELECT query_hash FROM report_cache ORDER BY created_at DESC LIMIT 200)"
        )


def get_report_cache() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT query_hash,query,task_id,score,report,hits,created_at FROM report_cache"
        ).fetchall()
    return [dict(r) for r in rows]


def touch_report_cache(query_hash: str) -> None:
    _execute("UPDATE report_cache SET hits=hits+1 WHERE query_hash=?", (query_hash,))


def report_cache_stats() -> dict[str, Any]:
    with _connect() as conn:
        r = conn.execute(
            "SELECT COUNT(*) n, COALESCE(SUM(hits),0) hits FROM report_cache"
        ).fetchone()
        hit_tokens = conn.execute(
            "SELECT COALESCE(SUM(cache_hit_tokens),0) n, "
            "COALESCE(SUM(prompt_tokens+completion_tokens),0) total FROM llm_calls"
        ).fetchone()
    return {
        "entries": r["n"] or 0,
        "hits": r["hits"] or 0,
        "llm_cache_hit_tokens": hit_tokens["n"] or 0,
        "llm_total_tokens": hit_tokens["total"] or 0,
    }


# ---------------- 长期记忆 ----------------
def save_memory(user_id: str, session_id: str, key: str, value: str) -> None:
    _execute(
        "INSERT OR REPLACE INTO memories(user_id,session_id,key,value,updated_at) VALUES(?,?,?,?,?)",
        (user_id, session_id, key, value, _now()),
    )


def get_memories(user_id: str, session_id: str) -> dict[str, str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT key,value FROM memories WHERE user_id=? AND session_id=?",
            (user_id, session_id),
        ).fetchall()
    return {r["key"]: r["value"] for r in rows}

# 同一偏好出现 >= 2 次才落库，避免用户随口一句"这次简短点"被当成永久偏好
_pref_hits: dict[tuple[str, str, str], int] = {}
def observe_preference(user_id: str, session_id: str, key: str, value: str) -> None:
    k = (user_id, session_id, key)   # 与表主键三字段对齐
    _pref_hits[k] = _pref_hits.get(k, 0) + 1
    if _pref_hits[k] >= 2:
        save_memory(user_id, session_id, key, value)   # 复用现成的，不改原函数


# ---------------- 统计看板 ----------------
def overview() -> dict[str, Any]:
    with _connect() as conn:
        t = conn.execute(
            "SELECT COUNT(*) n, "
            "SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) ok, "
            "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) bad, "
            "AVG(duration_ms) dur, AVG(revision_count) rev FROM tasks"
        ).fetchone()
        l = conn.execute(
            "SELECT SUM(prompt_tokens+completion_tokens) tok FROM llm_calls"
        ).fetchone()
        s = conn.execute("SELECT COUNT(*) n FROM search_calls").fetchone()
        c = conn.execute(
            "SELECT SUM(cache_hit) hits, COUNT(*) n FROM search_calls"
        ).fetchone()
    n = t["n"] or 0
    return {
        "total_tasks": n,
        "success_tasks": t["ok"] or 0,
        "failed_tasks": t["bad"] or 0,
        "avg_duration_ms": int(t["dur"] or 0),
        "total_tokens": l["tok"] or 0,
        "total_search_calls": s["n"] or 0,
        "cache_hit_rate": round((c["hits"] or 0) / max(c["n"] or 0, 1), 3),
        "avg_revisions": round(t["rev"] or 0, 2),
    }


def node_costs() -> list[dict[str, Any]]:
    """按节点统计 Token / 延迟 —— 数据中台的核心视图。"""
    with _connect() as conn:
        llm = conn.execute(
            "SELECT node, COUNT(*) calls, AVG(latency_ms) avg_ms, "
            "SUM(prompt_tokens+completion_tokens) tokens "
            "FROM llm_calls GROUP BY node ORDER BY tokens DESC"
        ).fetchall()
        search = conn.execute(
            "SELECT node, COUNT(*) calls, AVG(latency_ms) avg_ms FROM search_calls GROUP BY node"
        ).fetchall()
    result: dict[str, dict[str, Any]] = {}
    for r in llm:
        tokens = r["tokens"] or 0
        result[r["node"]] = {
            "node": r["node"], "calls": r["calls"],
            "avg_latency_ms": int(r["avg_ms"] or 0), "total_tokens": tokens,
            # DeepSeek 定价约 ¥1/百万输入 + ¥2/百万输出，粗估用于演示
            "total_cost_estimate": round(tokens / 1_000_000 * 1.5, 4),
        }
    for r in search:
        node = r["node"]
        item = result.setdefault(node, {
            "node": node, "calls": 0, "avg_latency_ms": 0,
            "total_tokens": 0, "total_cost_estimate": 0.0,
        })
        item["calls"] += r["calls"] or 0
        # 取 llm 与 search 延迟的加权平均
        prev, n = item["avg_latency_ms"], item["calls"] - (r["calls"] or 0)
        s_ms = int(r["avg_ms"] or 0)
        s_n = r["calls"] or 0
        item["avg_latency_ms"] = int((prev * n + s_ms * s_n) / max(n + s_n, 1))
    return sorted(result.values(), key=lambda x: (x["total_tokens"], x["calls"]), reverse=True)


def daily_trend(limit: int = 14) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT substr(created_at,1,10) day, COUNT(*) tasks, "
            "AVG(duration_ms) avg_ms FROM tasks GROUP BY day ORDER BY day DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]