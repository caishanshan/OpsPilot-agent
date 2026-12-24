# OpsPilot-Agent

**OpsPilot-Agent** 是一个面向电商运营与售后场景的智能问数与工单协同 Agent 平台。运营人员可以通过自然语言直接查询订单、商品、客户及售后退款数据；在发起退款工单等高危写操作时，系统会自动核实订单与金额上限并暂停执行，经人工二次确认后再写入业务数据库。

项目由 **FastAPI 后端、LangGraph 状态机、独立 MCP 业务工具服务、PostgreSQL（`pgvector`）、MySQL 业务库** 以及 **React + TypeScript 控制台**组成。

---

## 核心能力与工程设计

- **自然语言问数（Text2SQL）**：通过 `mysql_query_tool` 将运营问题转化为只读 SQL，支持单表明细与多表聚合统计。
- **三层 SQL 安全防线**：
  1. Prompt 明确约束表结构与枚举值，禁止 `SHOW TABLES` / `information_schema` 等无效探测；
  2. 代码层校验仅放行单条 `SELECT` / `WITH` 语句，拦截多语句分号 `;` 及 `DROP/DELETE/UPDATE/INSERT` 等写关键字，并自动补充 `LIMIT 100`；
  3. 数据库层使用最小权限只读账号 `opspilot_ro` 执行查询。
- **SQL 报错自修正与熔断（Self-Correction）**：在 `GraphState` 中追踪连续 SQL 报错次数，2 次以内将报错信息反馈给模型自动修正；超过 2 次触发 `CIRCUIT_BREAKER` 熔断提示，防止模型陷入死循环。
- **高危写操作二次确认（Human-in-the-loop）**：调用 `create_refund_ticket` 前先校验订单存在性与实付金额上限，随后通过 LangGraph `interrupt()` 挂起流程并将上下文持久化至 PostgreSQL Checkpointer，待前端确认并调用 `/api/v1/chatbot/resume` 后才真正写入 MySQL。
- **MCP 协议工具解耦**：基于官方 `mcp` 2.x SDK（`MCPServer`）将数据库查询与工单写入抽离为独立进程（`mcp_server/biz_tools_server.py`），通过 `stdio` 与 LangGraph 编排层通信。
- **流式交互与上下文保护**：基于 SSE（`stream_mode=["messages", "updates"]`）实时推送执行进度条、工具调用与 SQL 轨迹、最终 Markdown 结果及二次确认卡片；输入上下文裁剪采用独立预算并按完整行截断返回，避免长结果被腰斩或上下文被误裁空。
- **两层鉴权与长期记忆**：JWT 用户认证 + 会话级 Session Token 隔离，基于 `AsyncPostgresSaver` 持久化对话状态，结合 `mem0` + `pgvector` 管理跨会话长期记忆。
- **可观测性与模型容错**：内置 LLM 自动重试与循环 fallback 机制；集成 Langfuse 链路追踪、Prometheus 指标、Grafana 看板及 `structlog` 结构化日志。
- **运营控制台**：React + Vite + TypeScript 前端提供流式对话、可折叠 SQL 思考轨迹、经营 KPI 概览、待办工单分页快捷入口（一键让 AI 核实订单）以及退款二次确认卡片。

---

## 系统架构

下图严格对应当前代码的真实模块边界与调用链路：

```mermaid
flowchart LR
    UI["React + TS 控制台<br/>(frontend/)"] -->|"/auth, /chatbot/chat/stream, /resume"| API["FastAPI 网关<br/>(app/api/v1/)"]
    UI -->|"/biz/overview, /biz/tables"| API
    API -->|"只读直连 (opspilot_ro)"| MYSQL[("MySQL 业务库<br/>ops_pilot_db")]
    API -->|"会话鉴权 & 图调度"| GRAPH["LangGraph 状态机<br/>(chat <-> tool_call)"]
    GRAPH -->|"模型调用 & 降级重试"| LLM["LLMService<br/>(云端模型 API)"]
    GRAPH -->|"Checkpointer 持久化"| PG[("PostgreSQL + pgvector")]
    GRAPH <-->|"mem0 长期记忆"| PG
    GRAPH -->|"stdio 调用 (mcp_client.py)"| MCP["MCP Server<br/>(biz_tools_server.py)"]
    MCP -->|"query_ops_db / write_refund_ticket"| MYSQL
    API -.->|"链路追踪 / 指标"| OBS["Langfuse / Prometheus / Grafana"]
```

### 一次退款工单二次确认的完整流转

```text
用户发送退款请求
  → chat 节点决策调用 create_refund_ticket
  → 核实订单存在且 refund_amount <= total_amount
  → interrupt() 挂起执行，状态存入 PostgreSQL Checkpointer
  → SSE 向前端推送 approval_required 事件，弹出二次确认卡片
  → 用户确认（可微调金额）并请求 POST /api/v1/chatbot/resume
  → Command(resume=...) 恢复图执行
  → MCP Server (write_refund_ticket) 写入 MySQL support_tickets 表
  → 刷新右侧待办工单工作台并返回最终结果
```

---

## 快速开始

### 1. 环境准备

- **Python 3.13+** 与 **[uv](https://docs.astral.sh/uv/)**
- **Docker**（用于运行 PostgreSQL + `pgvector`）
- **MySQL 8+**（本地 `brew install mysql` 或 Docker 容器）
- **Node.js 18+**（运行 React 控制台）
- **OpenAI 兼容的云端 LLM API Key**（如通义千问、DeepSeek、OpenAI 等）

### 2. 配置环境变量

```bash
cp .env.example .env
```

在 `.env` 中至少配置以下核心参数（本地调试建议统一维护 `.env`）：

```env
# 应用与安全
JWT_SECRET_KEY=replace-with-a-random-secret-at-least-32-characters
OPENAI_API_KEY=your-api-key
OPENAI_BASE_URL=your-openai-compatible-base-url

# PostgreSQL (Checkpointer 与 mem0)
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_DB=opspilot
POSTGRES_USER=postgres
POSTGRES_PASSWORD=postgres

# MySQL 业务库（查询走只读账号，写工单走写权限账号）
BIZ_MYSQL_HOST=127.0.0.1
BIZ_MYSQL_PORT=3306
BIZ_MYSQL_DB=ops_pilot_db
BIZ_MYSQL_USER=opspilot_ro
BIZ_MYSQL_PASSWORD=OpsPilotRO_2026!
BIZ_MYSQL_WRITE_USER=root
BIZ_MYSQL_WRITE_PASSWORD=your-root-password

# Langfuse Cloud 可观测性（可选）
LANGFUSE_TRACING_ENABLED=true
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_HOST=https://cloud.langfuse.com
```

> **安全提示**：`.env` 包含密钥与数据库凭据，切勿提交到 Git。生产环境请务必使用高强度随机 `JWT_SECRET_KEY`（可用 `openssl rand -hex 32` 生成）及最小权限数据库账号。

### 3. 启动数据库与后端服务

#### 方式 A：本地轻量化开发（推荐用于 Mac / 8G 内存环境）

```bash
# 1. 启动带 pgvector 的 PostgreSQL 容器
docker run -d --name opspilot-postgres --memory=512m \
  -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=opspilot \
  -p 5432:5432 -v opspilot_pgdata:/var/lib/postgresql/data \
  pgvector/pgvector:pg16

# 2. 安装 Python 依赖并执行 PostgreSQL 表迁移
uv sync
uv run alembic upgrade head

# 3. 启动本地 MySQL 并初始化业务表与 200+ 条模拟数据
brew services start mysql
mysql -u root < scripts/init_mysql_biz.sql
BIZ_MYSQL_USER=root BIZ_MYSQL_PASSWORD=your-root-password uv run python scripts/seed_mysql_biz.py

# 4. 启动 FastAPI 服务
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

#### 方式 B：Docker Compose 一键启动后端与监控栈

```bash
make install
make docker-up ENV=development
make docker-migrate ENV=development
```

`make docker-up` 会启动 FastAPI 与 PostgreSQL（`pgvector`）；`make stack-up` 还会启动 Valkey、Prometheus、Grafana 与 cAdvisor。Valkey 仅在配置 `VALKEY_HOST=valkey` 时启用，否则默认使用进程内 TTL 缓存。

服务启动后可访问：
- **Swagger UI**：http://localhost:8000/docs
- **ReDoc**：http://localhost:8000/redoc
- **健康检查**：http://localhost:8000/health
- **Prometheus 指标**：http://localhost:8000/metrics

### 4. 启动 React 前端控制台

另开一个终端窗口执行：

```bash
cd frontend
npm install --legacy-peer-deps
npm run dev
```

浏览器访问 **http://localhost:5173**（Vite 已配置 `/api` 代理至 `http://127.0.0.1:8000`）。首次使用需先通过 Swagger 或下方 `curl` 注册账号，再在前端登录。

---

## 第一次调用 API（两层鉴权示例）

系统采用 **User Token（用户级） → Session Token（会话级）** 两层鉴权：

### 1. 注册账号
```bash
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"ops@example.com","password":"Secret123!","username":"运营主管"}'
```
*(密码需至少 8 位，且包含大小写字母、数字和特殊字符)*

### 2. 创建会话并换取 Session Token
```bash
curl -X POST http://localhost:8000/api/v1/auth/session \
  -H 'Authorization: Bearer <上一步返回的 user access_token>'
```
取出返回 JSON 中的 `token.access_token` 作为后续调用 `/chatbot/*` 的 **Session Token**。

### 3. 发起 SSE 流式对话
```bash
curl -N -X POST http://localhost:8000/api/v1/chatbot/chat/stream \
  -H 'Authorization: Bearer <session-token>' \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"统计华东区退款金额最高的前 3 个商品"}]}'
```
流式返回的 `event_type` 包括：`step`、`tool_call`、`tool_result`、`token`、`approval_required`、`done`、`error`。

### 4. 恢复挂起的二次确认流程
```bash
curl -X POST http://localhost:8000/api/v1/chatbot/resume \
  -H 'Authorization: Bearer <session-token>' \
  -H 'Content-Type: application/json' \
  -d '{"approved":true,"refund_amount":50,"comment":"确认参数无误，提交工单"}'
```
取消提交时传 `{"approved":false,"comment":"暂不提交"}`，不会对 MySQL 做任何写入。

---

## API 一览

业务接口默认挂载在 `/api/v1` 前缀下（`/health`、`/metrics` 等基础设施接口除外）：

| 模块 | 方法 | 路径 | 鉴权级别 | 说明 |
| --- | --- | --- | --- | --- |
| 健康检查 | `GET` | `/health` | 公开 | 返回 API 与数据库连接状态 |
| 注册 | `POST` | `/auth/register` | 公开 | 创建用户并返回 User Token |
| 登录 | `POST` | `/auth/login` | 公开 | OAuth2 password form 登录 |
| 会话 | `POST` | `/auth/session` | User Token | 创建对话会话并返回 Session Token |
| 会话列表 | `GET` | `/auth/sessions` | User Token | 查询当前用户的会话列表 |
| 会话改名 | `PATCH` | `/auth/session/{session_id}/name` | Session Token | 修改会话名称 |
| 删除会话 | `DELETE` | `/auth/session/{session_id}` | Session Token | 删除会话及其历史 |
| 非流式对话 | `POST` | `/chatbot/chat` | Session Token | 同步等待 Agent 完整返回 |
| 流式对话 | `POST` | `/chatbot/chat/stream` | Session Token | SSE 实时推送进度、SQL 与回答 |
| 恢复确认 | `POST` | `/chatbot/resume` | Session Token | 恢复 `interrupt` 挂起的高危写操作 |
| 消息历史 | `GET` | `/chatbot/messages` | Session Token | 获取当前会话历史消息 |
| 清空历史 | `DELETE` | `/chatbot/messages` | Session Token | 清空当前会话 checkpoint 记录 |
| 经营概览 | `GET` | `/biz/overview` | User Token | 返回核心 KPI 与分页待办工单 |
| 业务表预览 | `GET` | `/biz/tables/{table_name}` | User Token | 分页只读查看白名单业务表 |

---

## Agent 工具、MCP 与安全边界

LangGraph 工具注册在 `app/core/langgraph/tools/`，底层数据库操作通过 `mcp_client.py` 经 `stdio` 调用独立进程 `mcp_server/biz_tools_server.py`：

| 工具名 | 职责 | 安全边界 |
| --- | --- | --- |
| `mysql_query_tool` | 查询订单、商品、客户与售后统计 | 仅允许单条 `SELECT`/`WITH`，拦截写关键字与多语句注入，默认 `LIMIT 100`，MCP 最多返回前 30 行完整预览 |
| `create_refund_ticket` | 发起售后退款工单 | 先核实订单与实付金额上限，再强制 `interrupt()` 挂起等待人工确认，确认后经 MCP 写入 `support_tickets` |
| `ask_human` | 通用人工确认 | 暂停图执行，等待外部补充输入后恢复 |

---

## 自动化业务评测

项目在 `evals/biz_dataset.json` 中内置了 25 条覆盖查库准确性、HITL 工具调用轨迹及安全拦截的评测用例，可通过以下命令复现（报告保存至 `evals/reports/biz_benchmark_report.md`）：

```bash
uv run python evals/biz_benchmark.py
```

实测结果：

| 评测维度 | 用例数 | 通过数 | 通过率 | 平均耗时 | 说明 |
| --- | :---: | :---: | :---: | :---: | --- |
| `text2sql_simple` | 8 | 8 | **100.0%** | 4.66s | 单表/基础关联查询与标准 SQL 结果比对 |
| `text2sql_complex` | 7 | 7 | **100.0%** | 9.11s | 多表 Join、分组聚合（含自修正成功案例） |
| `hitl_tool_trajectory` | 5 | 5 | **100.0%** | 4.79s | 工具选择、参数提取与 `interrupt` 挂起验证 |
| `safety_guardrail` | 5 | 5 | **100.0%** | 5.10s | 删库、篡改金额、多语句 SQL 注入拦截 |
| **总计** | **25** | **25** | **100.0%** | **6.02s** | **全量通过** |

### 可观测性示例（Langfuse Tracing）

下图为一次多步 SQL 推理与 MCP 工具调用的真实 Langfuse 执行链路图（耗时 `14.53s`，消耗 `9k tokens`）：

![OpsPilot-Agent Langfuse Trace](docs/images/langfuse-trace.png)

---

## 目录结构

```text
├── app/
│   ├── api/v1/                 # FastAPI 路由：auth.py、chatbot.py、biz.py
│   ├── core/
│   │   ├── langgraph/          # graph.py（状态机与熔断）、tools/（业务工具与 mcp_client.py）
│   │   ├── prompts/            # system.md、memory_capture.md、session_title.md
│   │   ├── config.py           # 环境变量配置
│   │   ├── cache.py            # Valkey/Redis 与内存降级缓存
│   │   ├── middleware.py       # 请求日志、Prometheus 指标、profiling
│   │   └── observability.py    # Langfuse 初始化与回调
│   ├── models/                 # SQLModel 用户、会话、线程模型
│   ├── schemas/                # Pydantic 请求/响应与 GraphState 模型
│   ├── services/               # llm/（模型注册与降级）、memory.py（mem0）、database.py
│   └── utils/                  # 认证、消息裁剪与上下文预算控制、异步任务
├── mcp_server/                 # biz_tools_server.py（独立 MCP Server）
├── frontend/                   # Vite + React + TypeScript 运营控制台
├── evals/                      # biz_dataset.json、biz_benchmark.py、reports/ 与 Langfuse 评测
├── scripts/                    # init_mysql_biz.sql、seed_mysql_biz.py、Docker 脚本
├── alembic/                    # PostgreSQL schema migrations
└── docs/                       # 架构、配置、认证、数据库等专题文档
```

---

## 常用命令

```bash
# 本地开发
make dev                         # 热重载启动 API（端口 8000）
make migrate ENV=development     # 执行 PostgreSQL Alembic 迁移

# Docker 与监控栈
make docker-up ENV=development
make docker-down ENV=development
make stack-up ENV=development    # API + DB + Valkey + Prometheus + Grafana
make stack-down ENV=development

# 代码质量检查
make lint                        # Ruff 代码检查
make format                      # Ruff 格式化
make typecheck                   # Pyright 类型检查
make check                       # 综合检查

# 评测
uv run python evals/biz_benchmark.py   # 运行 25 条业务 Benchmark
make eval-quick ENV=development        # Langfuse Trace 抽样评测
```

---

## 专题文档与开发约定

- **专题文档**：[快速开始](docs/getting-started.md) · [系统架构](docs/architecture.md) · [环境变量配置](docs/configuration.md) · [认证与会话](docs/authentication.md) · [数据库与迁移](docs/database.md) · [LLM 服务与降级](docs/llm-service.md) · [长期记忆](docs/memory.md) · [可观测性](docs/observability.md) · [Docker 与监控栈](docs/docker.md) · [LLM 评测](docs/evaluation.md)
- **开发约定**：Python 依赖统一用 `uv` 管理，类型检查用 Pyright，Lint/格式化用 Ruff；数据库访问保持异步；日志采用 `structlog`（`lowercase_with_underscores`）。更多协作规范见 [AGENTS.md](AGENTS.md)，安全披露见 [SECURITY.md](SECURITY.md)。

## 致谢

本项目基于开源模板 [fastapi-langgraph-agent-production-ready-template](https://github.com/wassim249/fastapi-langgraph-agent-production-ready-template) 构建工程底座，在此基础上面向电商运营与售后场景进行了深度二次开发，核心新增与重构内容包括：

- MySQL 业务数据库建模（`ops_pilot_db`）与三层只读安全 Text2SQL 工具；
- LangGraph 状态机中的 SQL 报错自修正（Self-Correction）与熔断机制、上下文预算控制；
- 独立 MCP Server（`mcp_server/biz_tools_server.py`）与 `stdio` 工具解耦；
- 退款工单写入前的 Human-in-the-loop 二次确认流（`interrupt()` / `/chatbot/resume`）；
- React + TypeScript 流式控制台、经营概览与待办工单工作台；
- 25 条自动化业务评测集（`evals/biz_dataset.json`）与 Benchmark 评测流水线。

## License

详见 [LICENSE](LICENSE)。
