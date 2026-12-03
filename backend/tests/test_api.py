"""集成测试：FastAPI TestClient 打真实路由，但不调用 LLM / Tavily。

面试讲法：
「我用 TestClient 做了接口层集成测试，覆盖缓存命中短路、任务不存在 404、
重复中止 409 等边界。关键是全程不调外部 API——CI 里几秒跑完、零成本、
不会因为 DeepSeek 抽风导致测试红灯。」
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.config import settings
from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


# ---------------- 健康检查与统计 ----------------
class TestBasicEndpoints:
    def test_health(self, client):
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

    def test_stats_overview_empty(self, client):
        r = client.get("/api/stats/overview")
        assert r.status_code == 200
        d = r.json()
        assert d["total_tasks"] == 0
        assert d["success_tasks"] == 0

    def test_stats_nodes_and_trend(self, client):
        assert client.get("/api/stats/nodes").status_code == 200
        assert client.get("/api/stats/trend").status_code == 200
        assert client.get("/api/stats/cache").status_code == 200

    def test_get_missing_task_returns_404(self, client):
        assert client.get("/api/research/task_not_exist").status_code == 404

    def test_cancel_missing_task_returns_409(self, client):
        assert client.post("/api/research/task_not_exist/cancel").status_code == 409

    def test_approve_missing_task_returns_409(self, client):
        r = client.post("/api/research/task_not_exist/approve", json={"approved": True})
        assert r.status_code == 409


# ---------------- 语义缓存短路（核心集成路径）----------------
class TestCacheShortCircuit:
    def seed_cache(self, query="比亚迪2025年出海战略与海外销量"):
        db.save_report_cache(
            "hash_seed", query, "task_seed", 78.0,
            "## 一、背景\n比亚迪2025年海外销量1049601辆，同比增长145% [1]。\n## 二、参考来源\n[1] 年报\n",
        )

    def test_exact_query_short_circuits(self, client):
        self.seed_cache()
        r = client.post("/api/research", json={"query": "比亚迪2025年出海战略与海外销量"})
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "success"      # 未走 Agent
        assert body["from_cache"] is True

        task = client.get(f"/api/research/{body['task_id']}").json()
        assert task["status"] == "success"
        assert task["progress"] == 100
        assert "语义缓存命中" in task["current_step"]
        assert task["report"] and "1049601" in task["report"]
        assert Path(task["report_path"]).exists()

        # 埋点正确
        events = client.get(f"/api/events/{body['task_id']}").json()["events"]
        assert any(e["event"] == "cache_hit" for e in events)

    def test_force_bypasses_cache(self, client):
        self.seed_cache()
        r = client.post("/api/research", json={"query": "比亚迪2025年出海战略与海外销量", "force": True})
        assert r.status_code == 200
        body = r.json()
        assert body["from_cache"] is False     # 走真实 Agent（后台任务会启动）
        # 立即取消，避免真的烧 token
        client.post(f"/api/research/{body['task_id']}/cancel")

    def test_dangerous_near_match_not_cached(self, client):
        """不同主体不能命中缓存——这是 0.70 阈值的核心防线。"""
        self.seed_cache("比亚迪出海战略")
        r = client.post("/api/research", json={"query": "特斯拉出海战略"})
        assert r.json()["from_cache"] is False
        client.post(f"/api/research/{r.json()['task_id']}/cancel")

    def test_cache_stats_reflect_hit(self, client):
        self.seed_cache()
        client.post("/api/research", json={"query": "比亚迪2025年出海战略与海外销量"})
        stats = client.get("/api/stats/cache").json()
        assert stats["entries"] == 1
        assert stats["hits"] == 1


# ---------------- 任务生命周期 ----------------
class TestTaskLifecycle:
    @pytest.fixture
    def no_background_agent(self, monkeypatch):
        """阻止 submit() 真起 Agent 后台任务——TestClient 每次请求独立事件循环，
        真任务会因循环关闭而失败。这里 mock 掉 create_task，只测 API 层生命周期语义。"""
        import asyncio

        class DummyTask:
            def done(self): return False
            def cancel(self): return True

        def fake_create_task(coro):
            coro.close()          # 关闭未 await 的协程，消除 RuntimeWarning
            return DummyTask()

        monkeypatch.setattr(asyncio, "create_task", fake_create_task)

    def test_cancel_running_task(self, client, no_background_agent):
        r = client.post("/api/research", json={"query": "一个用于测试取消的问题"})
        tid = r.json()["task_id"]
        cancel = client.post(f"/api/research/{tid}/cancel")
        assert cancel.status_code == 200
        assert cancel.json()["status"] == "cancelled"

        task = client.get(f"/api/research/{tid}").json()
        assert task["status"] == "cancelled"

        # 重复取消应 409
        assert client.post(f"/api/research/{tid}/cancel").status_code == 409

    def test_cancelled_task_appears_in_list(self, client, no_background_agent):
        r = client.post("/api/research", json={"query": "生命周期测试问题"})
        tid = r.json()["task_id"]
        client.post(f"/api/research/{tid}/cancel")
        tasks = client.get("/api/tasks").json()["tasks"]
        assert any(t["task_id"] == tid and t["status"] == "cancelled" for t in tasks)

    def test_ws_endpoint_connects(self, client):
        with client.websocket_connect("/api/ws/test-thread") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "connected"
            assert msg["thread_id"] == "test-thread"
