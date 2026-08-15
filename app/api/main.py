"""FastAPI 应用装配入口：集中创建模型、知识库、记忆、执行器和路由。"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import cast

# 直接执行文件时，Python 只把 app/api 加入搜索路径；这里补入项目根目录。
if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.tools import BaseTool
from langchain_openai import OpenAIEmbeddings
from pydantic import SecretStr

from app.adapters.pms import PmsAdapter, build_pms_adapter
from app.agents import AgentDependencies, KnowledgeRetriever
from app.agents.complaint_agent import ComplaintAgent
from app.agents.facility_agent import FacilityAgent
from app.agents.faq_rag_agent import FaqRagAgent
from app.agents.invoice_agent import InvoiceAgent
from app.agents.pms_agent import PmsAgent
from app.agents.room_service_agent import RoomServiceAgent
from app.api.admin_api import router as admin_router
from app.api.chat_api import router as chat_router
from app.api.webhook import router as webhook_router
from app.core.admin_auth import AdminAuthenticator
from app.core.agent_router import ModelGateway, QwenModelGateway, UnconfiguredModelGateway
from app.core.config import BASE_DIR, Settings, settings
from app.core.guest_auth import GuestSessionAuthenticator, GuestVerificationRateLimiter
from app.core.observability import (
    MetricsRegistry,
    ObservabilityMiddleware,
    configure_logging,
)
from app.core.readiness import ReadinessChecker
from app.core.state_manager import Intent, StateManager
from app.execution import (
    ActionExecutor,
)
from app.execution.factory import build_action_adapter
from app.memory import MemoryManager
from app.memory.long_memory import LongMemory
from app.memory.short_memory import InMemoryShortMemory, ShortMemory
from app.rag.synchronizer import KnowledgeIndexSynchronizer
from app.rag.vector_store import HotelKnowledgeBase, UnavailableKnowledgeBase
from app.revenue.service import (
    EventDiscovery,
    EventIntelligenceService,
    UnavailableEventDiscovery,
    WebEventDiscoveryAgent,
)
from app.skills import skill_registry
from app.tools import HotelTools
from app.tools.web_search import create_qwen_web_search_tool
from app.workflow.flow_engine import FlowEngine
from app.workflow.graph_builder import build_graph
from app.workflow.node_register import NodeRegister


def build_runtime(
    current: Settings,
) -> tuple[ModelGateway, KnowledgeRetriever]:
    """根据配置创建模型与知识库；缺少密钥时返回明确的不可用实现。"""

    if not current.dashscope_api_key:
        return UnconfiguredModelGateway(), UnavailableKnowledgeBase()
    model = QwenModelGateway(
        api_key=current.dashscope_api_key,
        base_url=current.dashscope_base_url,
        model=current.chat_model,
    )
    embeddings = OpenAIEmbeddings(
        api_key=SecretStr(current.dashscope_api_key),
        base_url=current.dashscope_base_url,
        model=current.embedding_model,
        check_embedding_ctx_length=False,
    )
    knowledge = HotelKnowledgeBase(
        docs_dir=BASE_DIR / "app" / "rag" / "docs",
        embeddings=embeddings,
        qdrant_url=current.qdrant_url,
        collection=current.qdrant_alias,
        collection_prefix=current.qdrant_collection,
        vector_size=current.embedding_dimensions,
        score_threshold=current.retrieval_score_threshold,
        auto_index=False,
    )
    return cast(ModelGateway, model), cast(KnowledgeRetriever, knowledge)


def create_app(
    database_path: Path | None = None,
    *,
    model: ModelGateway | None = None,
    knowledge: KnowledgeRetriever | None = None,
    memory: MemoryManager | None = None,
    web_search: BaseTool | None = None,
    pms: PmsAdapter | None = None,
    event_discovery: EventDiscovery | None = None,
    current_settings: Settings = settings,
) -> FastAPI:
    """组装一个可运行应用，并允许测试注入模型、知识库和记忆替身。"""

    # 状态库必须先完成迁移校验，避免服务带着旧表结构接收请求。
    state = StateManager(
        database_path or current_settings.state_database,
        auto_migrate=database_path is not None or current_settings.auto_migrate,
    )
    short_memory = (
        InMemoryShortMemory(current_settings.session_ttl_seconds)
        if current_settings.short_memory_backend == "memory"
        else ShortMemory(
            current_settings.redis_url,
            current_settings.session_ttl_seconds,
        )
    )
    runtime_memory = MemoryManager(
        short_memory,
        LongMemory(
            host=current_settings.mysql_host,
            port=current_settings.mysql_port,
            user=current_settings.mysql_user,
            password=current_settings.mysql_password,
            database=current_settings.mysql_database,
            encryption_key=current_settings.memory_encryption_key,
            retention_days=current_settings.memory_retention_days,
        ),
        require_consent=current_settings.require_memory_consent,
        post_stay_days=current_settings.post_stay_memory_days,
        conversation_retention_days=current_settings.conversation_retention_days,
        retention_days_loader=lambda: int(
            state.get_setting("conversation_retention_days")
            or current_settings.conversation_retention_days
        ),
        timezone=current_settings.timezone,
        default_session_ttl_seconds=current_settings.session_ttl_seconds,
    )
    selected_memory = memory or runtime_memory
    runtime_model, runtime_knowledge = build_runtime(current_settings)
    selected_model = model or runtime_model
    selected_knowledge = knowledge or runtime_knowledge
    selected_pms = pms or build_pms_adapter(current_settings)
    tools = HotelTools(selected_pms, state)
    metrics = MetricsRegistry()
    configure_logging(current_settings.log_level)
    action_adapter = build_action_adapter(current_settings)
    executor = ActionExecutor(state, action_adapter, metrics=metrics)
    # 联网搜索只在显式启用且已有模型密钥时注册，防止静默伪造实时信息。
    selected_web_search = web_search or (
        create_qwen_web_search_tool(
            api_key=current_settings.dashscope_api_key,
            base_url=current_settings.dashscope_base_url,
            model=current_settings.chat_model,
        )
        if current_settings.dashscope_api_key and current_settings.web_search_enabled
        else None
    )
    selected_event_discovery = event_discovery or (
        WebEventDiscoveryAgent(selected_web_search, selected_model)
        if selected_web_search is not None and selected_model.configured
        else UnavailableEventDiscovery()
    )
    event_intelligence = EventIntelligenceService(
        selected_event_discovery,
        selected_pms,
        state,
        horizon_days=current_settings.event_horizon_days,
        max_price_uplift=current_settings.event_max_price_uplift,
        timezone=current_settings.timezone,
    )
    dependencies = AgentDependencies(
        selected_model,
        tools,
        selected_knowledge,
        current_settings.timezone,
        selected_web_search,
    )
    agents = {
        Intent.PMS: PmsAgent(dependencies),
        Intent.ROOM_SERVICE: RoomServiceAgent(dependencies),
        Intent.FACILITY: FacilityAgent(dependencies),
        Intent.COMPLAINT: ComplaintAgent(dependencies),
        Intent.INVOICE: InvoiceAgent(dependencies),
        Intent.FAQ: FaqRagAgent(dependencies),
    }
    graph = build_graph(selected_model, NodeRegister(agents), state)
    knowledge_update_lock = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(api: FastAPI) -> AsyncIterator[None]:
        sync_task: asyncio.Task[None] | None = None
        event_scan_task: asyncio.Task[None] | None = None
        memory_purge_task: asyncio.Task[None] | None = None
        if isinstance(selected_knowledge, HotelKnowledgeBase):
            synchronizer = KnowledgeIndexSynchronizer(
                selected_knowledge,
                state,
                knowledge_update_lock,
                poll_seconds=current_settings.knowledge_sync_seconds,
            )
            api.state.knowledge_synchronizer = synchronizer
            sync_task = asyncio.create_task(
                synchronizer.run(),
                name="knowledge-index-synchronizer",
            )
        if current_settings.event_scan_interval_seconds > 0:
            async def scan_events_periodically() -> None:
                while True:
                    await asyncio.sleep(current_settings.event_scan_interval_seconds)
                    try:
                        await event_intelligence.scan()
                    except Exception as exc:
                        await asyncio.to_thread(
                            state.audit,
                            "event-intelligence",
                            "event_scan_failed",
                            {"error_type": type(exc).__name__},
                        )

            event_scan_task = asyncio.create_task(
                scan_events_periodically(),
                name="event-intelligence-scanner",
            )
        if (
            isinstance(selected_memory, MemoryManager)
            and current_settings.memory_purge_interval_seconds > 0
        ):

            async def purge_memory_periodically() -> None:
                while True:
                    try:
                        purged = await selected_memory.purge_expired()
                        if purged:
                            await asyncio.to_thread(
                                state.audit,
                                "memory-retention",
                                "expired_guest_memory_purged",
                                {"purged": purged},
                            )
                    except Exception as exc:
                        await asyncio.to_thread(
                            state.audit,
                            "memory-retention",
                            "guest_memory_purge_failed",
                            {"error_type": type(exc).__name__},
                        )
                    await asyncio.sleep(current_settings.memory_purge_interval_seconds)

            memory_purge_task = asyncio.create_task(
                purge_memory_periodically(),
                name="guest-memory-retention-purger",
            )
        try:
            yield
        finally:
            for task in (sync_task, event_scan_task, memory_purge_task):
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task

    api = FastAPI(
        title="成功酒店智能服务系统",
        version="0.2.0",
        lifespan=lifespan,
    )
    api.state.settings = current_settings
    api.state.metrics = metrics
    api.state.admin_authenticator = AdminAuthenticator(current_settings)
    api.state.guest_authenticator = GuestSessionAuthenticator(current_settings)
    api.state.guest_verification_limiter = GuestVerificationRateLimiter(
        current_settings.guest_verification_rate_limit_per_minute
    )
    api.state.state_manager = state
    api.state.tools = tools
    api.state.action_adapter = action_adapter
    api.state.executor = executor
    api.state.pms = selected_pms
    api.state.model = selected_model
    api.state.knowledge = selected_knowledge
    api.state.knowledge_docs_dir = (
        selected_knowledge.docs_dir
        if isinstance(selected_knowledge, HotelKnowledgeBase)
        else BASE_DIR / "app" / "rag" / "docs"
    )
    api.state.knowledge_update_lock = knowledge_update_lock
    api.state.memory = selected_memory
    api.state.engine = FlowEngine(graph, state, selected_memory, metrics)
    api.state.event_intelligence = event_intelligence
    api.state.skill_registry = skill_registry
    readiness_checker = ReadinessChecker(
        selected_model,
        selected_knowledge,
        selected_memory,
        cache_seconds=current_settings.readiness_cache_seconds,
    )
    api.state.readiness = readiness_checker
    api.add_middleware(ObservabilityMiddleware, metrics=metrics)
    api.include_router(chat_router)
    api.include_router(admin_router)
    api.include_router(webhook_router)
    api.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

    @api.get("/", include_in_schema=False)
    async def home() -> FileResponse:
        """返回成功酒店住客智能服务页面。"""

        return FileResponse(BASE_DIR / "static" / "index.html")

    @api.get("/admin", include_in_schema=False)
    async def admin_console() -> FileResponse:
        """返回与住客端隔离的酒店管理操作台。"""

        return FileResponse(BASE_DIR / "static" / "admin.html")

    @api.get("/health")
    async def health() -> dict[str, str | bool | dict[str, bool]]:
        """返回主要依赖的配置与连通状态，便于本地诊断。"""

        return {
            "status": "ok",
            "runtime": "local",
            "llm_configured": selected_model.configured,
            "chat_model": selected_model.model_name,
            "knowledge_backend": selected_knowledge.backend,
            "pms_adapter": selected_pms.mode,
            "pms": await selected_pms.health(),
            "web_search": selected_web_search is not None,
            "short_memory_backend": selected_memory.short_memory_backend,
            "memory": await selected_memory.health(),
        }

    @api.get("/health/live")
    async def liveness() -> dict[str, str]:
        """仅证明进程仍能响应，不检查外部依赖。"""

        return {"status": "ok"}

    @api.get("/health/ready")
    async def readiness() -> JSONResponse:
        """真实探测模型、Qdrant、会话记忆和 MySQL，未就绪时返回 503。"""

        result = await readiness_checker.check()
        return JSONResponse(
            status_code=200 if result["ready"] else 503,
            content={"status": "ready" if result["ready"] else "not_ready", **result},
        )

    @api.get("/metrics", response_class=PlainTextResponse)
    async def prometheus_metrics(
        x_metrics_token: str = Header(default=""),
    ) -> str:
        """输出 Prometheus 文本指标；配置令牌后要求调用方鉴权。"""

        if current_settings.metrics_token and x_metrics_token != current_settings.metrics_token:
            raise HTTPException(status_code=401, detail="invalid metrics token")
        return metrics.render()

    return api


app = create_app()


if __name__ == "__main__":
    # 兼容 PyCharm 直接运行本文件；部署环境仍建议使用 uvicorn 模块命令。
    import uvicorn

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8000,
        log_level=settings.log_level.lower(),
    )
