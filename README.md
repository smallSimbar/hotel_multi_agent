
# 成功酒店多 Agent 智能服务系统

一个面向酒店住客服务与运营管理的多 Agent 示例系统。项目使用 FastAPI 暴露 API 和静态页面，
使用 LangGraph 编排意图识别与专项 Agent，通过 Qdrant 检索酒店知识，并用 Redis、MySQL/SQLite
保存会话、状态、审批、执行任务和审计记录。

> 项目定位：可运行、可测试的工程示例与二次开发底座，不是开箱即用的生产酒店系统。
> 默认的 PMS 和审批后动作均为模拟实现；接入真实订单、支付或住客数据前，必须完成供应商协议适配、
> 权限审计、数据合规、契约测试和灾备演练。

## 功能演示

### 住客智能服务台

![住客智能服务首页](docs/images/guest-home.png)

住客可使用自然语言或快捷入口咨询早餐、客房用品、设施和接送服务；住客编号与房号必须先由 PMS
核验当前入住关系，身份、会话和记忆授权随后由服务端签名凭据绑定。

### 快捷服务

![早餐快捷服务](docs/images/guest-breakfast-service.png)

快捷服务只展示酒店已经确认的信息。价格、营业调整等不确定内容会提示住客向前台或餐厅再次确认。

### 酒店运营管理后台

![酒店运营管理后台](docs/images/admin-overview.png)

后台集中展示审批、服务任务、执行队列、审计、业务手册、数据保留策略，以及本地事件与房价建议。
房价模块默认只给出建议，不会自动修改 PMS。

## 核心能力

- 多意图拆分与并行调度：一次请求可分派到 PMS、客房服务、设施、客诉、发票和 FAQ Agent。
- 运行时业务 Skill：六类能力具有固定 ID、版本、风险等级和最小工具白名单，响应与审计可回溯版本。
- 酒店知识库：业务手册进入 Qdrant；索引通过活动别名切换，支持版本查看与回滚。
- 模拟 PMS：从 `hotel_data/` 读取房型、房间、住客、预订、入住、账单与日期价格。
- 风险闭环：高风险订单或资金动作必须经过人工审批，再进入持久化执行队列。
- 记忆治理：短期记忆与长期画像分离；长期画像需住客授权，管理端可设置保留上限和执行删除。
- 运营后台：审批、执行任务、服务任务、审计、知识手册、留存策略、市场事件和调价建议。
- 可观测性：结构化日志、Trace ID、存活/就绪探针和 Prometheus 文本指标。
- 安全边界：PMS 住客核验、HttpOnly 签名会话、管理员 JWT/Scope、会话级幂等、RAG 投毒检查、
  Worker 租约 fencing 和生产配置启动校验。

## 系统链路

```mermaid
flowchart LR
    Guest["住客页面 / API"] --> Check["输入与安全预检"]
    Check --> Graph["LangGraph 工作流"]
    Graph --> Router["意图拆分与路由"]
    Router --> Agents["专项 Agent 集群"]
    Agents --> RAG["Qdrant 酒店知识"]
    Agents --> PMS["PMS 适配器"]
    Agents --> Tasks["服务任务"]
    Agents --> Risk{"高风险动作？"}
    Risk -- 否 --> Reply["聚合响应"]
    Risk -- 是 --> Approval["人工审批"]
    Approval --> Queue["持久化执行队列"]
    Queue --> Worker["独立 Worker"]
    Worker --> Gateway["模拟或 HTTPS 业务网关"]
    Gateway --> Audit["结果回写与审计"]
```

核心请求路径：

```text
HTTP 请求 → 安全预检 → LangGraph → 专项 Agent → RAG/工具 → 聚合响应与审计
```

高风险动作路径：

```text
风险识别 → 人工审批 → 持久化任务 → Worker 认领 → 适配器调用 → 重试/回写 → 审计
```

## 技术栈

版本以 `pyproject.toml`、`requirements*.txt` 和 Compose 文件为准。

| 层级 | 技术 | 当前版本/用途 |
| --- | --- | --- |
| 语言 | Python | `>=3.13,<3.15` |
| Web/API | FastAPI | `0.139.2` |
| ASGI | Uvicorn | `0.51.0` |
| Agent 编排 | LangGraph | `1.2.9` |
| LLM 抽象 | LangChain / langchain-openai | `1.3.14` / `1.3.5` |
| 大模型 | 通义千问兼容 OpenAI API | 默认 `qwen-plus`，可通过环境变量修改 |
| 向量检索 | Qdrant / langchain-qdrant | Qdrant `v1.18.2`，客户端集成 `1.1.0` |
| 短期记忆 | Redis | 容器镜像 `7.4-alpine` |
| 业务数据 | MySQL / SQLite | MySQL `8.4`；SQLite 用于测试和轻量本地状态 |
| 数据模型 | Pydantic | `2.13.4` |
| 外部网关 HTTP 客户端 | HTTPX | `0.28.1` |
| 加密 | cryptography | `49.0.0` |
| 测试与质量 | HTTPX2 / Pytest / Ruff / MyPy | `2.9.0` / `9.1.1` / `0.15.22` / `2.3.0` |
| 部署 | Docker / Docker Compose | API、Worker、迁移、索引与基础设施分角色运行 |
| 前端 | 原生 HTML / CSS / JavaScript | 无 Node.js 构建步骤 |

## 目录说明

```text
hotel_multi_agent/
├─ app/
│  ├─ adapters/pms/       # 模拟 PMS 与 HTTPS PMS 适配器
│  ├─ agents/             # PMS、客房、设施、客诉、发票、FAQ Agent
│  ├─ api/                # 住客、管理端、Webhook 路由
│  ├─ core/               # 配置、路由、安全、状态、可观测性、就绪检查
│  ├─ execution/          # 审批后动作、适配器和 Worker
│  ├─ memory/             # Redis 短期记忆与 MySQL 长期记忆
│  ├─ rag/                # 知识文档、索引管理和向量检索
│  ├─ revenue/            # 本地事件发现与房价建议
│  ├─ skills/             # 业务 Skill 清单、版本和工具权限上下文
│  ├─ storage/            # 数据库迁移入口
│  ├─ tools/              # PMS、OTA、支付、保洁、短信、联网搜索工具
│  └─ workflow/           # LangGraph 构建、节点注册和执行引擎
├─ data/                  # MySQL 初始化 SQL；本地 SQLite 文件会被忽略
├─ docs/                  # 架构、安全、外部参考与演示图片
├─ hotel_data/            # 不含真实个人信息的模拟 PMS 数据
├─ migrations/            # SQLite 与 MySQL 版本化迁移
├─ scripts/               # 发布质量门槛
├─ static/                # 住客端和管理端静态页面
├─ tests/                 # 单元、契约、安全和故障边界测试
├─ Dockerfile
├─ docker-compose.yml     # 本地基础设施
└─ compose.production.yml # 生产角色编排示例
```

## 启动前提

本地完整模式需要：

- Python 3.13；
- Docker Engine 与 Docker Compose v2；
- 至少 4 GB 可用内存；
- 可访问通义千问兼容接口的 `DASHSCOPE_API_KEY`(推荐：实际生产中可采用本地模型)；
- Windows PowerShell、macOS 或 Linux Shell。

仅查看前端页面和 OpenAPI 时可以不配置模型密钥，但对话、Embedding、知识索引与联网事件发现不会就绪。
`/health/live` 返回 200 只表示 API 进程存活；只有 `/health/ready` 返回 200 才表示模型、知识库、
短期记忆和 MySQL 等依赖均已就绪。

## 本地完整启动

### 1. 获取代码并创建虚拟环境

Windows PowerShell：

```powershell
git clone <你的仓库地址>
Set-Location hotel_multi_agent
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

macOS / Linux：

```bash
git clone <你的仓库地址>
cd hotel_multi_agent
python3.13 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -e ".[dev]"
```

如只运行系统、不做开发，可将最后一条安装命令替换为：

```bash
python -m pip install -r requirements.txt
```

### 2. 创建本地配置

Windows PowerShell：

```powershell
Copy-Item .env.local.example .env.local
```

macOS / Linux：

```bash
cp .env.local.example .env.local
```

至少填写：

```dotenv
DASHSCOPE_API_KEY=
HOTEL_ADMIN_TOKEN=一个仅用于本地开发的长随机字符串
```

将百炼 API Key 填在第一个等号后。不要提交 `.env.local`。示例配置默认使用模拟 PMS 与模拟动作适配器，
但 Redis、MySQL、Qdrant 仍由 Docker 提供。

### 3. 启动基础设施

```powershell
docker compose up -d
docker compose ps
```

首次启动需要拉取 Qdrant、Redis 和 MySQL 镜像。等待 MySQL 显示 `healthy` 后再执行迁移。

### 4. 执行数据库迁移

Windows PowerShell：

```powershell
.\.venv\Scripts\python.exe -m app.storage.migrate
```

macOS / Linux：

```bash
./.venv/bin/python -m app.storage.migrate
```

迁移命令应输出已应用的版本号。不要跳过这一步：API 启动时会校验迁移版本，生产 API 角色不应拥有
自动改表权限。

### 5. 部署知识索引

Windows PowerShell：

```powershell
.\.venv\Scripts\python.exe -m app.rag.manage_index deploy
.\.venv\Scripts\python.exe -m app.rag.manage_index status
```

macOS / Linux：

```bash
./.venv/bin/python -m app.rag.manage_index deploy
./.venv/bin/python -m app.rag.manage_index status
```

常用索引操作：

```powershell
# 部署 app/rag/docs 中的当前文档
python -m app.rag.manage_index deploy

# 查看活动版本
python -m app.rag.manage_index status

# 回滚到已有版本
python -m app.rag.manage_index rollback --version <版本号>
```

### 6. 启动 API

Windows PowerShell：

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000
```

macOS / Linux：

```bash
./.venv/bin/python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000
```

### 7. 启动审批动作 Worker

另开一个终端，在同一项目目录执行：

Windows PowerShell：

```powershell
.\.venv\Scripts\python.exe -m app.execution.worker
```

macOS / Linux：

```bash
./.venv/bin/python -m app.execution.worker
```

Worker 负责认领管理员批准后的持久化任务。只启动 API、不启动 Worker 时，审批可以完成，但后续动作会
停留在队列中。

### 8. 验证启动

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/live
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

macOS / Linux 可使用：

```bash
curl -s http://127.0.0.1:8000/health/live
curl -i http://127.0.0.1:8000/health/ready
```

常用入口：

| 入口 | 地址 |
| --- | --- |
| 住客服务台 | <http://127.0.0.1:8000/> |
| 运营管理后台 | <http://127.0.0.1:8000/admin> |
| OpenAPI / Swagger UI | <http://127.0.0.1:8000/docs> |
| 存活探针 | <http://127.0.0.1:8000/health/live> |
| 就绪探针 | <http://127.0.0.1:8000/health/ready> |
| 运行状态摘要 | <http://127.0.0.1:8000/health> |
| Prometheus 指标 | <http://127.0.0.1:8000/metrics> |

## 启动规则与运行约束

1. **依赖先于应用**：Qdrant、Redis、MySQL 启动后，依次执行迁移和索引部署，最后再启动 API 与 Worker。
2. **迁移先于接流量**：本地可使用 `HOTEL_AUTO_MIGRATE=true`；生产 API 和 Worker 必须为 `false`，
   只允许一次性 `migration` 角色执行迁移。
3. **API 与 Worker 分进程**：API 不直接执行审批后的真实动作；Worker 独立消费队列，避免 API 重启丢任务。
4. **存活不等于就绪**：编排平台应使用 `/health/live` 判断进程，使用 `/health/ready` 决定是否接流量。
5. **模拟不等于生产**：`simulated` 适配器只读写合成数据，不代表已经接入真实 PMS、订单或支付系统。
6. **风险动作必须审批**：高风险订单与资金动作不得绕过管理端审批，不得由市场扫描结果自动改价。
7. **知识变更原子生效**：只有新索引构建成功才切换活动别名；失败时保留旧文档与旧索引。
8. **密钥只从环境注入**：不得把 API Key、管理员令牌、JWT 密钥、数据库密码写入源码、镜像或仓库。
9. **生产拒绝弱配置**：启动校验会拒绝默认管理员令牌、弱 JWT/指标密钥、模拟适配器、内存会话后端和
   API 自动迁移等不安全组合。
10. **真实网关必须 HTTPS**：PMS 和审批动作的 HTTP 适配器要求 HTTPS、Bearer 凭据与幂等键。

推荐的停止顺序：

```powershell
# 先停止 API 和 Worker，再停止基础设施
docker compose down
```

如需同时删除本地 Compose 数据卷，必须明确知道数据不可恢复后再执行 `docker compose down -v`。

## 系统操作说明

### 住客端

1. 打开 <http://127.0.0.1:8000/>。
2. 点击右上角“入住信息”，填写模拟 PMS 中匹配的住客编号和在住房间；核验成功后浏览器只保存
   `HttpOnly + SameSite=Strict` 签名 Cookie，不保存可由 JavaScript 读取的 `session_id`。
3. 只有核验会话中绑定了记忆授权，系统才允许按配置读取和保存住客画像；客户端请求不能自行覆盖授权。
4. 可点击早餐、客房用品、酒店设施、接送服务等快捷入口，也可直接输入自然语言。
5. 普通服务会生成服务任务；需要订单变更、退款或资金操作时，响应会提示进入人工审批。
6. 页面提示“重要安排将由工作人员确认”是业务边界，不应删除或改成自动承诺。

### 管理后台

本地开发模式打开 <http://127.0.0.1:8000/admin>，在“管理 Token”中填写 `.env.local` 的
`HOTEL_ADMIN_TOKEN`，然后点击“刷新数据”。

- **运营概览**：查看待审批数、服务任务、审计事件和依赖健康度。
- **审批中心**：核对住客原始请求、结构化参数与风险原因，再批准或拒绝。
- **市场情报**：扫描已校验的本地事件，查看低置信度房价建议；发布前仍需管理人员确认。
- **服务任务**：查看客房用品、清洁、设施、接送与投诉等任务。
- **业务手册**：上传 `.md`、`.txt` 或 `.docx`，单文件最大 50 MB；同名上传表示替换。
- **执行任务**：查看 Worker 状态、尝试次数、结果，必要时对失败任务发起重试。
- **审计记录**：查看审批、重试、策略修改等关键操作。
- **数据策略**：设置对话最长保留天数，或按住客编号删除长期记忆。

开发令牌使用 `X-Admin-Token` 请求头，仅在 `HOTEL_ALLOW_LEGACY_ADMIN_TOKEN=true` 时可用。
生产必须关闭该选项并使用 `Authorization: Bearer <JWT>`。JWT 采用 HS256，并校验 `sub`、`iss`、
`aud`、`exp`、`nbf` 与接口所需 Scope。

### 模拟 PMS

`HOTEL_PMS_ADAPTER=simulated` 时使用 `hotel_data/`：

- `hotel.json`：酒店基础信息；
- `room_types.json`：房型与标准价；
- `rooms.json`：房间与停用状态；
- `guests.json`：合成住客；
- `reservations.json`：预订；
- `stays.json`：入住；
- `folios.json`：账单；
- `rates.json`：日期价格覆盖。

数据不包含真实住客资料。发布到模拟 PMS 的日期价格会原子写入 `rates.json`，因此演示调价功能前建议
保留该文件副本，或在演示结束后恢复样例数据。

## 主要 API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/v1/guest/session` | PMS 核验入住并签发住客会话 |
| `POST` | `/api/v1/guest/session/renew` | 以已核验身份开启新会话 |
| `POST` | `/api/v1/chat` | 认证后的同步对话 |
| `POST` | `/api/v1/chat/stream` | 认证后的 NDJSON 处理进度与最终响应（非模型 token 流） |
| `GET` | `/api/v1/chat/history` | 当前签名会话的最近脱敏记录 |
| `GET` | `/api/v1/admin/approvals` | 待处理审批 |
| `POST` | `/api/v1/admin/approvals/{id}` | 批准或拒绝 |
| `GET` | `/api/v1/admin/service-tasks` | 服务任务 |
| `GET` | `/api/v1/admin/executions` | 执行队列 |
| `POST` | `/api/v1/admin/executions/{id}/retry` | 重试失败任务 |
| `GET` | `/api/v1/admin/audit` | 审计记录 |
| `GET` | `/api/v1/admin/skills` | 当前业务 Skill 版本与工具权限 |
| `GET/PUT` | `/api/v1/admin/knowledge/manuals` | 查看或更新业务手册 |
| `GET` | `/api/v1/admin/revenue/events` | 已校验本地事件 |
| `GET/PUT` | `/api/v1/admin/revenue/recommendations` | 查看或修改调价建议 |
| `POST` | `/api/v1/admin/revenue/scan` | 立即扫描事件 |
| `POST` | `/api/v1/admin/revenue/recommendations/publish` | 发布明确选择的建议 |
| `GET/PUT` | `/api/v1/admin/settings/retention` | 对话保留策略 |
| `DELETE` | `/api/v1/admin/guest-memory/{guest_id}` | 删除长期记忆 |
| `GET` | `/api/v1/webhooks/health` | Webhook 接收端占位健康检查 |

请求与响应的完整模型请以 Swagger UI 为准。

## 关键环境变量

完整列表和注释见 `.env.local.example` 与 `.env.production.example`。

| 变量 | 本地默认/示例 | 作用 |
| --- | --- | --- |
| `DASHSCOPE_API_KEY` | 空，必须自行填写 | 模型、Embedding 与联网工具凭据 |
| `HOTEL_CHAT_MODEL` | `qwen-plus` | 对话与路由模型 |
| `HOTEL_EMBEDDING_MODEL` | `text-embedding-v4` | 知识向量模型 |
| `HOTEL_QDRANT_URL` | `http://127.0.0.1:6333` | Qdrant 地址 |
| `HOTEL_SHORT_MEMORY_BACKEND` | `redis` | `redis` 或仅开发用 `memory` |
| `HOTEL_REDIS_URL` | `redis://127.0.0.1:6379/0` | 短期记忆 |
| `HOTEL_GUEST_SESSION_SECRET` | 必须替换 | 住客签名会话独立密钥 |
| `HOTEL_GUEST_SESSION_TTL_SECONDS` | `14400` | 住客身份会话有效期 |
| `HOTEL_GUEST_VERIFICATION_RATE_LIMIT_PER_MINUTE` | `10` | 单客户端 PMS 核验频率上限 |
| `HOTEL_DATABASE_URL` | 本地 MySQL URL | 状态、审批、执行和审计 |
| `HOTEL_PMS_ADAPTER` | `simulated` | `simulated` 或 `http` |
| `HOTEL_ACTION_ADAPTER` | `simulated` | 审批后动作适配器 |
| `HOTEL_ADMIN_TOKEN` | 必须替换 | 仅开发用管理令牌 |
| `HOTEL_ALLOW_LEGACY_ADMIN_TOKEN` | 本地 `true` | 生产必须为 `false` |
| `HOTEL_ADMIN_JWT_SECRET` | 本地可空 | 生产至少 32 个字符 |
| `HOTEL_MEMORY_ENCRYPTION_KEY` | 本地可空 | 生产长期记忆加密密钥 |
| `HOTEL_MEMORY_PURGE_INTERVAL_SECONDS` | `86400` | 过期长期画像物理清理周期 |
| `HOTEL_METRICS_TOKEN` | 本地可空 | 配置后访问 `/metrics` 必须携带令牌 |
| `HOTEL_EVENT_SCAN_INTERVAL_SECONDS` | `7200` | `0` 表示关闭后台定时扫描 |
| `HOTEL_AUTO_MIGRATE` | 本地 `true` | 生产 API/Worker 必须为 `false` |

## 生产部署示例

生产编排文件是安全边界示例，不包含负载均衡、TLS 终止、备份、告警或供应商网关实现。

```powershell
Copy-Item .env.production.example .env.production
# 使用密钥管理系统注入真实值，不要提交 .env.production
docker compose -f compose.production.yml up --build -d
```

Compose 启动顺序为：

```text
MySQL/Qdrant/Redis
        ↓
一次性数据库迁移 + 一次性知识索引
        ↓
API + Worker
```

上线前至少完成：

- 替换全部 `replace-me` 和占位酒店地址；
- 关闭旧管理令牌，配置强 JWT 密钥与最小 Scope；
- 接入真实 PMS HTTPS 网关与审批动作 HTTPS 网关；
- 配置长期记忆加密、数据库备份、Redis 持久化和 Qdrant 备份；
- 配置反向代理、TLS、来源限制、WAF/限流、指标采集与告警；
- 对住客授权、保留期限、删除请求和审计访问完成法律与安全评审；
- 运行契约测试、故障注入、恢复演练和灰度验证。

## 测试与发布门槛

Windows：

```powershell
.\scripts\release_gate.ps1
```

跨平台等价命令：

```bash
python -m pytest
python -m ruff check .
python -m mypy app
docker compose config --quiet
```

当前测试覆盖住客会话隔离、API、Agent/Skill 路由、工具权限、RAG 投毒、记忆、幂等并发、Worker
租约 fencing、PMS 适配契约、安全、可观测性、联网搜索和收益建议等关键边界。CI 配置位于
`.github/workflows/ci.yml`。

## 常见问题

### `/health/live` 正常，但 `/health/ready` 返回 503

这是依赖未就绪，不是探针冲突。查看返回 JSON 中的模型、知识库、短期记忆和 MySQL 状态，确认已经：

1. 启动 Compose 基础设施；
2. 配置有效的 `DASHSCOPE_API_KEY`；
3. 执行数据库迁移；
4. 部署知识索引；
5. 使用正确的 Redis 与 MySQL 地址。

### 对话提示“未配置 DASHSCOPE_API_KEY”

检查 `.env.local` 是否位于项目根目录，并重启 API。不要把密钥写入 `.env.local.example`。

### 管理后台提示 `admin authentication required`

页面自带的 `admin` 只是输入框占位值。请填入 `.env.local` 中实际的 `HOTEL_ADMIN_TOKEN` 后刷新。

### 审批通过后任务一直不执行

确认独立 Worker 已启动，并检查“执行任务”中的状态与错误。API 不会代替 Worker 执行动作。

### 知识问答不可用

确认 Qdrant 已启动、Embedding 模型可访问，并执行过 `python -m app.rag.manage_index deploy`。

## 已知边界

- Webhook 当前只有接收端健康检查，没有实现外部 OTA 事件处理。
- 模拟 PMS 只有合成数据，无法代表真实供应商字段、锁房语义、账务规则或一致性保证。
- 市场情报缺少历史预订节奏、取消率、竞品实时价等生产信号，建议明确标记为低置信度。
- 微博、抖音、快手等数据只能通过正式授权接口接入，不能依赖未公开接口或页面抓取。
- 本项目没有替代酒店员工的最终确认，也不应自动承诺退款、价格、车辆或重要行程。

更多设计与安全说明：

- [架构与运行边界](docs/ARCHITECTURE.md)
- [威胁模型](docs/THREAT_MODEL.md)
- [外部参考核验](docs/EXTERNAL_REFERENCES.md)

## 开源发布前检查

当前目录中的本地密钥文件、缓存、虚拟环境和构建产物不应进入开源仓库。首次推送前建议逐项确认：

```powershell
git status --short
git ls-files .env.local .env.production data/*.db
git log --all -- .env.local .env.production
```

- `git ls-files` 不应列出私有环境文件、本地数据库或日志；
- 如果密钥文件曾进入任何 Git 提交，仅从当前目录删除并不安全：应立即轮换其中的所有凭据，再使用经过
  审核的历史重写流程清理仓库；
- 使用可信的 Secret Scanner 扫描当前树和完整提交历史；
- 检查 `hotel_data/`、测试夹具、截图和文档中没有真实住客、员工或供应商数据；
- 确认截图不包含真实令牌、住客编号、房号或内部域名；
- 在公开仓库中启用分支保护、依赖更新和密钥扫描，并要求 Pull Request 通过 CI；
- 再次运行发布门槛，并从一个全新克隆目录按本文档完成冷启动验证。

## 贡献

欢迎提交 Issue 和 Pull Request。修改代码时请保持现有边界：

1. Agent 不直接访问第三方系统，统一通过工具或适配器；
2. 新增高风险动作必须接入审批、幂等执行与审计；
3. 修复缺陷时先补充可复现测试；
4. 提交前运行发布门槛；
5. 不提交真实住客数据、密钥、数据库文件、日志或本地 IDE 配置。

## 许可证

本项目使用 [Apache License 2.0](LICENSE)。
