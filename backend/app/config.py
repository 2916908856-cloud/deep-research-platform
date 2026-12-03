"""全局配置：全部通过环境变量 / .env 注入，dev 与 prod 分离。"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[1]          # backend/
PROJECT_ROOT = BASE_DIR.parent                           # deep-research-platform/


class Settings(BaseSettings):
    """应用配置。生产环境请务必覆盖 SECRET_KEY 与数据库路径。"""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---------- LLM (DeepSeek，OpenAI 兼容接口) ----------
    deepseek_api_key: str = Field(default="", alias="DEEPSEEK_API_KEY")
    deepseek_base_url: str = Field(default="https://api.deepseek.com/v1", alias="DEEPSEEK_BASE_URL")
    deepseek_model: str = Field(default="deepseek-chat", alias="DEEPSEEK_MODEL")
    llm_temperature: float = Field(default=0.3, alias="LLM_TEMPERATURE")
    llm_timeout: int = Field(default=120, alias="LLM_TIMEOUT")

    # ---------- 搜索 (Tavily) ----------
    tavily_api_key: str = Field(default="", alias="TAVILY_API_KEY")
    max_results_per_query: int = Field(default=5, alias="MAX_RESULTS_PER_QUERY")

    # ---------- 工作流约束 ----------
    max_revisions: int = Field(default=3, alias="MAX_REVISIONS")
    pass_score: float = Field(default=80.0, alias="PASS_SCORE")
    max_todo_items: int = Field(default=5, alias="MAX_TODO_ITEMS")

    # ---------- 数据中台 ----------
    db_path: str = Field(default=str(PROJECT_ROOT / "data" / "research.db"), alias="DB_PATH")
    reports_dir: str = Field(default=str(PROJECT_ROOT / "data" / "reports"), alias="REPORTS_DIR")

    # ---------- 缓存 ----------
    cache_enabled: bool = Field(default=True, alias="CACHE_ENABLED")
    cache_ttl_seconds: int = Field(default=3600, alias="CACHE_TTL_SECONDS")

    # ---------- 报告语义缓存 ----------
    # 相似问题直接复用历史报告，跳过整条 Agent 链路；阈值越高越保守。
    # 0.70：命中完全相同 / 标点差异 / 简称替换 / 加语气词等改写；
    # 挡住「同主题不同角度」(0.667) 与「不同主体」(0.571) 的误命中。
    # 实测正例 0.70~1.0、危险区 0.57~0.67、负例 0.0，0.70 是安全余量与命中率的平衡点。
    report_cache_enabled: bool = Field(default=True, alias="REPORT_CACHE_ENABLED")
    report_cache_threshold: float = Field(default=0.70, alias="REPORT_CACHE_THRESHOLD")

    # ---------- 服务 ----------
    host: str = Field(default="127.0.0.1", alias="HOST")
    port: int = Field(default=8000, alias="PORT")
    cors_origins: str = Field(default="*", alias="CORS_ORIGINS")
    secret_key: str = Field(default="dev-only-change-me", alias="SECRET_KEY")

    @property
    def has_tavily(self) -> bool:
        return bool(self.tavily_api_key)

    def ensure_dirs(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.reports_dir).mkdir(parents=True, exist_ok=True)


@lru_cache()
def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s


settings = get_settings()