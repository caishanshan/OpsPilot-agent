# OpsPilot-Agent

OpsPilot-Agent 是一个面向电商运营与售后场景的智能运营副驾驶：运营人员可以用自然语言查询订单、商品、客户和退款工单数据，也可以发起退款工单，并在写入业务数据库前完成二次人工审批。

项目由 FastAPI API、LangGraph Agent、MCP 业务工具服务、PostgreSQL/pgvector、MySQL 业务库和 React 控制台组成。

## 能做什么

- **自然语言查数**：通过 `mysql_query_tool` 查询订单、商品、客户、销售和售后数据。
- **只读 SQL 防护**：业务查询仅允许单条 `SELECT`/`WITH`，自动补充 `LIMIT`，拦截写操作和高危 SQL。
- **退款工单审批**：创建退款工单前自动核实订单和金额，使用 LangGraph Human-in-the-loop 暂停流程，审批通过后才写入 MySQL。
- **流式交互**：通过 SSE 推送执行步骤、工具调用、工具结果、审批请求和最终回答。
- **会话与记忆**：JWT 用户认证、会话级对话历史、PostgreSQL checkpoint、mem0 + pgvector 长期记忆。
- **可观测性**：Langfuse LLM tracing、Prometheus 指标、Grafana 看板、structlog 结构化日志和慢请求 profiling。
- **模型容错**：LLM 重试、循环 fallback、总超时预算和结构化输出。
- **运营控制台**：React + Vite 前端提供聊天、SQL/工具轨迹、经营 KPI、待办工单和审批操作。

## 系统架构

```mermaid
flowchart LR
    UI[React 控制台] --> API[FastAPI]
    API --> AUTH[JWT 用户/会话认证]
    API --> GRAPH[LangGraph Agent]
    GRAPH --> LLM[LLM Service]
    GRAPH --> MCP[MCP 业务工具服务]
    MCP --> MYSQL[(MySQL 业务库)]
    GRAPH --> PG[(PostgreSQL + pgvector)]
    GRAPH --> MEM[mem0 长期记忆]
    API --> OBS[Langfuse / Prometheus / Grafana]
```

一次典型的退款流程如下：

```text
用户提问 → Agent 生成只读查询 → MCP 查询 MySQL
        → Agent 核实订单与退款金额
        → interrupt 暂停并等待人工审批
        → /chatbot/resume 恢复图执行
        → MCP 写入 support_tickets
```

## 快速开始

### 1. 准备环境

- Python 3.13+
- [uv](https://docs.astral.sh/uv/)
- Docker + Docker Compose
- 一个 OpenAI 兼容的 LLM API Key
- MySQL 8+（仅在使用业务数据查询和退款工单功能时需要）
- Node.js 18+（仅在运行 React 控制台时需要）

### 2. 配置环境变量

```bash
cp .env.example .env.development
```

至少修改以下配置：

```env
OPENAI_API_KEY=your-api-key
JWT_SECRET_KEY=replace-with-a-random-secret-at-least-32-characters
```

如果启用 MySQL 业务能力，补充业务库连接信息：

```env
BIZ_MYSQL_HOST=127.0.0.1
BIZ_MYSQL_PORT=3306
BIZ_MYSQL_DB=ops_pilot_db
BIZ_MYSQL_USER=opspilot_ro
BIZ_MYSQL_PASSWORD=your-readonly-password
BIZ_MYSQL_WRITE_USER=your-write-user
BIZ_MYSQL_WRITE_PASSWORD=your-write-password
```

> `.env`、`.env.development` 等文件包含密钥，不要提交到 Git。生产环境必须使用随机 JWT 密钥和独立的最小权限数据库账号。

### 3. 安装依赖并启动 API

```bash
make install
make docker-up ENV=development
make docker-migrate ENV=development
```

API 启动后可访问：

- Swagger UI：http://localhost:8000/docs
- ReDoc：http://localhost:8000/redoc
- 健康检查：http://localhost:8000/health
- Prometheus 指标：http://localhost:8000/metrics

`make docker-up` 会启动 FastAPI 和 PostgreSQL/pgvector；`make stack-up` 还会启动 Valkey、Prometheus、Grafana 和 cAdvisor。Valkey 只有在环境变量中设置 `VALKEY_HOST=valkey` 时才会被应用使用；否则使用进程内 TTL 缓存。

### 4. 初始化业务 MySQL（可选）

项目没有在 Docker Compose 中内置 MySQL。需要先准备一个 MySQL 数据库，然后执行：

```bash
mysql -h 127.0.0.1 -u root -p < scripts/init_mysql_biz.sql
# seed 脚本需要有写权限的账号；运行时可再切换到只读账号
BIZ_MYSQL_USER=root BIZ_MYSQL_PASSWORD=your-root-password \
  uv run python scripts/seed_mysql_biz.py
```

`init_mysql_biz.sql` 创建 `ops_pilot_db`、业务表和默认只读账号，`seed_mysql_biz.py` 写入演示数据。注意：seed 脚本会先清空业务表，仅适用于本地演示库。请根据实际 MySQL 权限配置 `BIZ_MYSQL_*` 环境变量。

### 5. 启动前端控制台（可选）

另开一个终端：

```bash
cd frontend
npm install
npm run dev
```

访问 http://localhost:5173。Vite 会把 `/api` 请求代理到 `http://127.0.0.1:8000`。

前端当前提供登录、创建会话、SSE 流式对话、工具/SQL 轨迹、经营概览、待办工单和退款审批操作。首次使用需要先通过 API 注册账号。

## 第一次调用 API

### 注册用户

```bash
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"Secret123!","username":"运营主管"}'
```

密码要求：至少 8 位，并同时包含大写字母、小写字母、数字和特殊字符。

### 创建会话

```bash
curl -X POST http://localhost:8000/api/v1/auth/session \
  -H 'Authorization: Bearer <user-token>'
```

使用返回的 `token.access_token` 作为会话 Token 调用聊天接口。

### 普通对话

```bash
curl -X POST http://localhost:8000/api/v1/chatbot/chat \
  -H 'Authorization: Bearer <session-token>' \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"统计华东区退款金额最高的前 3 个商品"}]}'
```

### SSE 流式对话

```bash
curl -N -X POST http://localhost:8000/api/v1/chatbot/chat/stream \
  -H 'Authorization: Bearer <session-token>' \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"查询待审批退款工单"}]}'
```

流事件的 `event_type` 包括：`step`、`tool_call`、`tool_result`、`token`、`approval_required`、`done` 和 `error`。

## API 一览

业务 API 默认挂载在 `/api/v1` 下；根路径的 `/health`、`/metrics` 等基础设施接口除外。

| 模块 | 方法 | 路径 | 说明 |
| --- | --- | --- | --- |
| 健康检查 | `GET` | `/health` | 返回 API、数据库状态 |
| 注册 | `POST` | `/auth/register` | 创建用户并返回用户 Token |
| 登录 | `POST` | `/auth/login` | OAuth2 password form 登录 |
| 会话 | `POST` | `/auth/session` | 创建会话并返回会话 Token |
| 会话列表 | `GET` | `/auth/sessions` | 查询当前用户的会话 |
| 会话改名 | `PATCH` | `/auth/session/{session_id}/name` | 修改会话名称 |
| 删除会话 | `DELETE` | `/auth/session/{session_id}` | 删除会话及其历史 |
| 对话 | `POST` | `/chatbot/chat` | 非流式 Agent 调用 |
| 流式对话 | `POST` | `/chatbot/chat/stream` | SSE 流式 Agent 调用 |
| 恢复流程 | `POST` | `/chatbot/resume` | 恢复人工审批暂停的图执行 |
| 消息历史 | `GET` | `/chatbot/messages` | 获取当前会话消息 |
| 清空历史 | `DELETE` | `/chatbot/messages` | 清空当前会话消息 |
| 经营概览 | `GET` | `/biz/overview` | KPI 与待办退款工单 |
| 业务表预览 | `GET` | `/biz/tables/{table_name}` | 分页查看白名单业务表 |

`/auth` 和 `/chatbot` 使用 JWT 认证；`/biz` 接口使用用户 Token。具体请求/响应模型以 Swagger UI 为准。

## Agent 工具与安全边界

当前注册到 LangGraph 的工具位于 `app/core/langgraph/tools/`：

| 工具 | 用途 | 安全边界 |
| --- | --- | --- |
| `mysql_query_tool` | 查询订单、商品、客户、销售和退款工单 | 仅允许单条 `SELECT`/`WITH`，禁止写操作，默认限制结果量 |
| `create_refund_ticket` | 创建退款工单 | 先核实订单和金额，再通过 `interrupt` 等待人工审批 |
| `ask_human` | 通用人工确认 | 暂停 Agent，等待外部输入后继续 |

业务 MCP Server 位于 `mcp_server/biz_tools_server.py`，使用 stdio 方式由 Agent 拉起。它暴露两个业务工具：

- `query_ops_db`：校验并执行只读 MySQL 查询，最多向 Agent 返回前 30 条预览记录。
- `write_refund_ticket`：仅在审批通过后写入 `support_tickets`，初始状态为“待财务打款”。

退款审批恢复请求示例：

```bash
curl -X POST http://localhost:8000/api/v1/chatbot/resume \
  -H 'Authorization: Bearer <session-token>' \
  -H 'Content-Type: application/json' \
  -d '{"approved":true,"refund_amount":50,"comment":"确认参数无误"}'
```

审批拒绝时发送 `{"approved":false,"comment":"暂不通过"}`，不会写入业务数据库。

## 目录结构

```text
app/
├── api/v1/                 # FastAPI 路由：认证、聊天、业务看板
├── core/
│   ├── langgraph/          # StateGraph 与 Agent 工具
│   ├── prompts/            # 系统提示词与记忆提示词
│   ├── config.py           # 环境变量配置
│   ├── cache.py            # Valkey/Redis 与内存缓存
│   ├── middleware.py       # 请求日志、指标、profiling
│   └── observability.py    # Langfuse 初始化
├── models/                 # SQLModel 用户、会话、线程模型
├── schemas/                # Pydantic 请求/响应模型
├── services/               # LLM、数据库、记忆、会话命名服务
└── utils/                  # 认证、消息处理、任务等公共逻辑
alembic/                    # PostgreSQL schema migrations
evals/                      # Langfuse trace evaluation framework
frontend/                   # React + Vite 运营控制台
mcp_server/                 # 本地 MCP 业务工具服务
scripts/                    # Docker、业务 MySQL 初始化与种子数据
docs/                       # 架构、配置、认证、数据库等专题文档
```

## 常用命令

```bash
# 本地开发
make dev                         # 热重载 API，端口 8000
make migrate ENV=development     # 在本机执行 Alembic migrations

# Docker
make docker-up ENV=development
make docker-down ENV=development
make docker-logs ENV=development
make stack-up ENV=development    # API + DB + Valkey + Prometheus + Grafana
make stack-down ENV=development

# 代码质量
make lint
make format
make typecheck
make check
make pre-commit

# 评测
make eval-quick ENV=development
make eval ENV=development
```

本地运行 `make dev` 时，`POSTGRES_HOST` 应指向 `localhost`；容器内运行时 Compose 会自动将其覆盖为 `db`。

## 配置与专题文档

- [快速开始](docs/getting-started.md)
- [系统架构](docs/architecture.md)
- [环境变量配置](docs/configuration.md)
- [认证与会话](docs/authentication.md)
- [数据库与迁移](docs/database.md)
- [LLM 服务、重试与 fallback](docs/llm-service.md)
- [长期记忆](docs/memory.md)
- [可观测性](docs/observability.md)
- [Docker 与监控栈](docs/docker.md)
- [LLM 评测](docs/evaluation.md)

## 开发约定

- Python 依赖使用 `uv` 管理；类型检查使用 Pyright，代码检查使用 Ruff。
- 所有数据库访问应保持异步；LLM 调用启用 Langfuse tracing。
- 日志使用 structlog，事件名采用 `lowercase_with_underscores`。
- 重试使用 tenacity；缓存只保存成功结果，不缓存错误。
- 新增路由时补充 rate limit、Pydantic schema 和对应文档。
- 提交前运行 `make check` 或 `make pre-commit`。

更完整的协作约定见 [AGENTS.md](AGENTS.md)。安全问题请参考 [SECURITY.md](SECURITY.md)，不要在公开 Issue 中披露敏感细节。

## License

详见 [LICENSE](LICENSE)。
