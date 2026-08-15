# 架构与运行边界

## 请求路径

`POST /api/v1/guest/session` 先通过 PMS 核验住客编号与当前在住房间，再签发绑定入住、会话和
记忆授权的 HMAC 凭据。`POST /api/v1/chat` 不接受客户端 `session_id` 或身份字段；它从 Bearer 或
HttpOnly Cookie 恢复可信主体，经请求与追踪 ID 中间件、安全预检和 LangGraph 总控规划后，先把多意图
拆成受枚举约束的独立子请求，再并行调用对应专项 Agent、Qdrant Retriever 或业务工具。
结果、耗时和脱敏审计使用同一个请求 ID 关联。

每个可路由意图解析到不可变的运行时 Skill 清单，清单包含 `skill_id`、语义版本、Agent、风险等级和
工具白名单。`ContextVar` 让并发任务各自持有最小工具权限；响应和完成审计记录实际 Skill 版本。

## 高风险动作

退款、押金退还、赔偿、支付、扣款、取消订单和发票红冲会在模型调用前被结构化规则识别。
审批决定和外部调用分离：API 事务只写入 `execution_jobs`，独立 Worker 再认领任务，并以
执行 ID 作为外部幂等键。失败任务按配置重试；Worker 崩溃后的超时租约会被重新排队。每次认领还会
生成 fencing token，完成或失败回写必须匹配本次租约，防止旧 Worker 的迟到结果覆盖新 Worker。

生产环境只能使用 HTTPS `http` 适配器。它调用：

`POST {HOTEL_ACTION_ADAPTER_URL}/v1/actions/{action}`

请求包含 `Authorization: Bearer ...`、`Idempotency-Key` 和白名单业务参数；成功响应必须包含
`external_reference`。具体 PMS、支付或 OTA 网关不属于本仓库，必须由实际供应商协议决定。

## 数据

- `hotel_data`：仅供 `SimulatedPmsAdapter` 使用的合成 PMS 数据；包含房型、房间、住客、
  预订、入住和账单，启动时检查引用一致性。
- MySQL：审批、执行任务、幂等结果、审计、会话状态和长期用户画像。
- 会话记忆：默认使用 Redis，也可在本地开发时切换为进程内存；统一保存 LangChain 消息历史。
- Qdrant：部署任务构建不可变版本集合，API 通过活动别名读取；支持原子切换与回滚。
- 长期画像：要求明确授权，可使用 Fernet 加密，设置到期时间并支持删除。
- 知识手册：管理员上传仍视为不可信供应链输入；向量化前检查提示注入、脚本/控制字符和 DOCX
  解压资源上限，拒绝记录不保存正文。
- 入住对话：TTL 为退房后 7 天，并受管理员设置的默认 30 天上限约束；模型在路由前使用最近
  6 轮消息补全省略的地点、对象和指代，改写结果必须重新经过安全检查。
- 被安全节点判定为提示注入的文本不进入短期或长期记忆；历史住客文本进入模型前标记为不可信数据，
  过期长期画像由周期任务物理清理。

对话幂等键以服务端会话为作用域并附带请求指纹；同键不同载荷返回 `409`，本地单进程内同键并发由
异步锁串行化。该锁不是跨进程一致性方案；未来横向扩展 API 前必须换成数据库或 Redis 原子 claim。

`/chat/stream` 在现有模型调用保持不变的约束下，只流式发送真实处理状态，最终结果一次发送；系统不把
完整模型结果的人为逐字切片宣称为 token streaming。原生 token 流需要未来显式改造模型网关契约。

数据库结构只通过 `migrations/mysql` 或 `migrations/sqlite` 版本化变更。生产 API 不自动修改
数据库，独立迁移进程完成后才启动。

## PMS 适配边界

Agent 只调用统一 `PmsAdapter`，不读取 `hotel_data`，也不依赖任何供应商字段。本地
`SimulatedPmsAdapter` 从合成数据计算房态；生产 `HttpPmsAdapter` 通过 HTTPS 网关读取真实
PMS。两种实现共用房态、住客核验、预订、入住、房间状态和账单查询契约。

## 管理与可观测性

管理接口使用 HS256 JWT，校验签发方、受众、过期时间和细粒度 scope。旧静态 Token 仅供
开发兼容，生产配置禁止启用。

系统输出 JSON 日志、Prometheus 格式指标、请求 ID 和 trace ID。深度就绪探针真实检查模型、
活动 Qdrant 索引、当前会话记忆后端和 MySQL，并缓存短时结果以控制模型调用成本。
审计记录操作人、认证方式、审批 ID、执行 ID 和 trace ID。
