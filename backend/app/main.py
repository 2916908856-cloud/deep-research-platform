"""FastAPI 应用入口。"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .api.routes import router
from .config import PROJECT_ROOT, settings
from .db import init_db

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    from .graph import get_graph

    await get_graph()  # 预热持久化 checkpointer 与编译图
    print(f"[init] SQLite -> {settings.db_path}")
    print(f"[init] Checkpoint -> {Path(settings.db_path).parent / 'checkpoints.db'}")
    print(f"[init] LLM -> {settings.deepseek_model} | Search -> " +
          ("Tavily" if settings.has_tavily else "未配置 TAVILY_API_KEY"))
    yield


app = FastAPI(
    title="DeepResearchOps API",
    description="多智能体深度调研 + 可观测性数据中台",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)

# 前端构建产物存在时直接托管，实现单端口访问
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend")