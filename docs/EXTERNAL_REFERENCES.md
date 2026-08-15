# 外部参考核验（更新于 2026-08-15）

## `daolv-hotel-booking-assistant`

搜索结果确认它是 `openclaw/skills` 仓库中
`skills/cnchenkai/daolv-hotel-booking-assistant` 的技能条目，而不是已核验的独立酒店
多 Agent 应用。第三方索引显示的约 1.9k Stars 指向整个 `openclaw/skills` 仓库，不能归因
于这个条目。搜索结果未提供可确认的条目许可证，因此本项目没有复制其代码或文本。

可独立借鉴的通用业务原则只有：下单前复核日期、住客数、币种、总价、早餐与退改政策；
库存与价格不确定时重新查询；不可编造政策。这些属于业务控制而非代码移植。

核验入口：

- https://playbooks.com/skills/openclaw/skills/daolv-hotel-booking-assistant
- https://level8.bg/tools/skills/daolv-hotel-booking-assistant

## 技术栈官方来源

- FastAPI PyPI：https://pypi.org/project/fastapi/ （MIT，支持 Python 3.13）
- Pydantic PyPI：https://pypi.org/project/pydantic/ （MIT，Production/Stable）
- Uvicorn PyPI：https://pypi.org/project/uvicorn/ （BSD-3-Clause）
- HTTPX PyPI：https://pypi.org/project/httpx/ （BSD-3-Clause，运行时外部网关客户端）
- Starlette TestClient：https://www.starlette.io/testclient/ （当前推荐测试依赖 `httpx2`）
- HTTPX2 PyPI：https://pypi.org/project/httpx2/ （BSD-3-Clause，仅测试客户端）
- LangChain 文档：https://docs.langchain.com/
- LangGraph 文档：https://docs.langchain.com/oss/python/langgraph/overview
- 阿里云百炼 LangChain 接入：https://help.aliyun.com/zh/model-studio/use-bailian-in-langchain
- Python asyncio：https://docs.python.org/3.13/library/asyncio.html
- Python sqlite3：https://docs.python.org/3.13/library/sqlite3.html
- Qdrant 本地安装：https://qdrant.tech/documentation/quick-start/
- Qdrant 创建集合：https://api.qdrant.tech/api-reference/collections/create-collection
- Qdrant 写入向量点：https://api.qdrant.tech/api-reference/points/upsert-points
- Qdrant 向量查询：https://api.qdrant.tech/api-reference/search/query-points/

版本采用精确锁定，但“最新”不是选择理由：FastAPI/Pydantic 用于契约验证，Uvicorn 是成熟
ASGI 服务端，`asyncio` 与 SQLite 则避免在固定拓扑 MVP 中引入不必要的分布式复杂度。
