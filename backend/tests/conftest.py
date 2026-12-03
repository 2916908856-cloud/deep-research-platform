"""测试隔离：每个测试用独立的临时 SQLite 库，绝不碰用户的真实数据。

面试讲解点：
- 测试污染生产数据是大忌，所以用 pytest fixture 把 settings.db_path 指到 tmp_path
- settings 是 lru_cache 单例，直接改属性即可；测试结束自动还原
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

# 让 pytest 能 import app.*
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db                    # noqa: E402
from app.config import settings       # noqa: E402


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """自动应用于所有测试：临时库 + 临时报告目录 + 清空偏好计数器。"""
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "test_research.db"))
    monkeypatch.setattr(settings, "reports_dir", str(tmp_path / "reports"))
    settings.ensure_dirs()
    db.init_db()

    # 偏好计数器是进程内全局字典，测试间必须清空避免串扰
    db._pref_hits.clear()
    yield
    db._pref_hits.clear()
