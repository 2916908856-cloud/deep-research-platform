# Deep Research Platform · 多 Agent 深度调研系统

一个基于 **LangGraph** 的企业级深度调研系统：Planner 拆解问题 → Searcher 并行检索 → Writer 生成报告 → Reviewer 两阶段审查 → **人工审批** → 交付。配套 SQLite 数据中台与可视化看板，全程真实 LLM（DeepSeek）+ 真实搜索（Tavily），无 Mock。

> 适合场景：竞品调研、投研分析、内部知识库问答。
> 设计目标：**不是"能跑就行"，而是"可观测、可干预、可验证"**。

---

## 快速开始

### 1. 环境要求
- Python 3.11+（推荐 3.12）
- Node.js 18+
- 一个 DeepSeek API Key + 一个 Tavily API Key

### 2. 后端

```bash
cd backend
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env        # 然后填入 DEEPSEEK_API_KEY 和 TAVILY_API_KEY

# 必须在 backend/ 目录下启动（否则 ModuleNotFoundError: No module named 'app'）
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

验证配置生效：

```bash
curl http://127.0.0.1:8000/api/health
# 应返回 {"status":"ok","llm":"deepseek-chat","tavily":true}
# tavily 为 false 说明进程没读到新填的 Key，重启服务即可
```

### 3. 前端

```bash
cd frontend
npm install
npm run dev                 # 开发模式，默认 http://127.0.0.1:5173
# 或 npm run build，产物由后端 StaticFiles 托管在 http://127.0.0.1:8000/
```

### 4. 跑一次调研

打开前端页面输入问题，或直接用 API：

```bash
curl -X POST http://127.0.0.1:8000/api/research \
  -H "Content-Type: application/json" \
  -d '{"query":"比亚迪2025年出海战略，要量化数据支撑"}'
```

流程走到 `waiting_approval` 时，前端会展示完整报告供你阅读，再选择 **批准交付 / 打回重写**。

---

## 核心设计

### 多 Agent 工作流（LangGraph）

```
Planner ──► Searcher ──► Writer ──► Reviewer ──┬── passed ──► human_gate ──► finalize
              ▲                                  │                              │
              └──────── feedback（打回补搜）───────┘                         人工批准/打回
```

- **Planner**：拆解为 3-5 个「主体 + 维度 + 时间」的检索关键词，注入长期偏好。
- **Searcher**：Tavily 真实检索 + 进程内 LRU/TTL 缓存 + 结果去重。
- **Writer**：基于资料成稿，保留 `best_draft`（避免"越改越差"）。
- **Reviewer**：**两阶段**——先跑纯代码规格检查（免费、100% 准确），通过后才调用 LLM 做质量审查。
- **human_gate**：`interrupt()` 暂停，人工读完报告再决策；`Command(resume=...)` 断点续跑。
- **持久化 checkpoint**：`AsyncSqliteSaver` 落盘 `data/checkpoints.db`，**服务重启后待审批任务仍可恢复**。

### 数据中台（差异化亮点）

SQLite 埋点记录每个任务的节点耗时、Token、成本、搜索命中、事件链：

| 表 | 用途 |
|---|---|
| `tasks` | 任务状态、评分、修订次数、耗时 |
| `events` | 全链路事件（节点开始/结束、审核结果、人工决策、缓存命中） |
| `llm_calls` | 每节点 Token、延迟、DeepSeek 前缀缓存命中量 |
| `search_calls` | 关键词、结果数、缓存命中 |
| `report_cache` | 语义缓存条目与命中次数 |
| `memories` | 长期偏好（同一会话命中 2 次才落库，防污染） |

前端 ECharts 看板展示 KPI、节点成本、任务趋势、成功率、节点明细表。

### 性能优化

1. **DeepSeek 上下文缓存**：SystemMessage 前置形成稳定前缀，命中 token 不计费且加速明显；命中量已埋点。
2. **报告语义缓存**：零依赖（字符 2-gram Jaccard + SequenceMatcher），相似度 ≥ 0.70 短路返回历史报告，秒级交付。阈值经过真实样本标定：挡住"比亚迪 vs 特斯拉"这类不同主体的误命中。
3. **两阶段审查**：规格问题在调用 LLM 前拦截，省掉无效重写。
4. **任务中止**：运行中的任务可随时取消，`asyncio.CancelledError` 保证清理逻辑完整执行。

---

## 测试与验证

```bash
cd backend
python -m pytest tests/ -q
# 44 passed —— 单元测试 + 集成测试，全程不调用外部 API，4 秒跑完、零成本
```

测试覆盖：LLM 输出畸形容错、规格审查判据、相似度阈值边界、缓存 LRU/TTL、偏好记忆两次落库、API 缓存短路、404/409 边界、任务取消、WebSocket。

效果基准（从真实运行数据统计，可复现）：

```bash
python -m tools.benchmark
# 或生成 Markdown 报告
python -m tools.benchmark --out ../data/效果基准报告.md
```

指标示例：累计 27 任务、平均耗时 35.5 秒、平均修订 0.44 次、writer 是最大瓶颈（17.5 秒）、搜索缓存命中 17/345。稳定期成功率 100%（详见 `data/效果基准报告.md` 的三种口径说明）。

---

## 项目结构

```
deep-research-platform/
├── backend/
│   ├── app/
│   │   ├── api/routes.py        # REST + WebSocket
│   │   ├── nodes/               # planner / searcher / writer / reviewer
│   │   ├── tools/               # 搜索缓存、报告语义缓存、基准脚本
│   │   ├── graph.py             # LangGraph 工作流与人工审批节点
│   │   ├── service.py           # 任务提交/恢复/中止
│   │   ├── db.py                # 数据中台存储层
│   │   └── monitor.py           # 事件总线
│   ├── tests/                   # 44 个自动化测试
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── views/               # 调研工作台 + 数据中台看板
│       └── api.ts
└── data/
    └── 效果基准报告.md          # 可展示的量化成果
```

---

## 常见问题

**Q: 报 `ModuleNotFoundError: No module named 'app'`**
A: 必须在 `backend/` 目录下启动 uvicorn，不要在根目录。

**Q: `/api/health` 显示 `"tavily": false`**
A: 服务进程在填 Key 之前就启动了。配置只在进程启动时读取一次，Stop 后重新 Run。

**Q: 点了批准却从头重跑 planner**
A: 旧版本用内存 checkpoint，服务重启后断点丢失。当前版本已改用 `AsyncSqliteSaver` 持久化，重启后可正常续跑。

**Q: PowerShell 里 `curl` 报错 / 中文变问号**
A: PowerShell 的 `curl` 是 `Invoke-WebRequest` 别名，请用 `curl.exe`；发中文 JSON 用 `ConvertTo-Json` + UTF-8 字节数组。

---

## 技术栈

后端：Python 3.12 / FastAPI / LangGraph 1.2 / LangChain / SQLite / Tavily / DeepSeek
前端：Vue 3 / TypeScript / Vite / ECharts
测试：pytest / FastAPI TestClient
