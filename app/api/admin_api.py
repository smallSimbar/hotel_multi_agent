"""管理端 API：审批、执行任务、审计与住客长期记忆治理。"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, runtime_checkable
from urllib.parse import unquote

from fastapi import APIRouter, Header, HTTPException, Request

from app.core.admin_auth import AdminAuthenticator, AdminPrincipal
from app.core.state_manager import (
    ApprovalDecision,
    RetentionPolicyUpdate,
    StateManager,
)
from app.memory import MemoryManager
from app.rag.vector_store import (
    SUPPORTED_MANUAL_EXTENSIONS,
    validate_manual_content,
)
from app.revenue.models import (
    PriceRecommendationUpdate,
    PublishRecommendationsRequest,
)

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
MAX_MANUAL_SIZE = 50 * 1024 * 1024


@runtime_checkable
class ManageableKnowledgeBase(Protocol):
    """后台更新知识索引所需的最小契约。"""

    async def deploy(self) -> dict[str, str | None]: ...

    async def status(self) -> dict[str, object]: ...


def authorize(
    request: Request,
    authorization: str,
    legacy_token: str,
    required_scope: str,
) -> AdminPrincipal:
    """完成管理员认证并校验当前接口要求的最小权限。"""

    authenticator: AdminAuthenticator = request.app.state.admin_authenticator
    return authenticator.authenticate(
        authorization=authorization,
        legacy_token=legacy_token,
        required_scope=required_scope,
    )


def knowledge_manager(request: Request) -> ManageableKnowledgeBase:
    """返回可部署的知识库；未配置 Embedding 时明确拒绝写入。"""

    knowledge = request.app.state.knowledge
    if not isinstance(knowledge, ManageableKnowledgeBase):
        raise HTTPException(status_code=503, detail="知识库未配置，无法更新索引")
    return knowledge


def manual_path(request: Request, encoded_filename: str) -> Path:
    """解析并限制上传文件只能位于业务手册目录。"""

    filename = unquote(encoded_filename).strip()
    if (
        not filename
        or filename in {".", ".."}
        or "/" in filename
        or "\\" in filename
        or Path(filename).name != filename
    ):
        raise HTTPException(status_code=400, detail="手册文件名无效")
    if Path(filename).suffix.lower() not in SUPPORTED_MANUAL_EXTENSIONS:
        raise HTTPException(status_code=400, detail="仅支持 .md、.txt 和 .docx 格式")
    docs_dir = Path(request.app.state.knowledge_docs_dir)
    docs_dir.mkdir(parents=True, exist_ok=True)
    return docs_dir / filename


def manual_metadata(path: Path) -> dict[str, str | int]:
    stat = path.stat()
    return {
        "filename": path.name,
        "size": stat.st_size,
        "format": path.suffix.lower().removeprefix("."),
        "updated_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
    }


async def restore_manual(target: Path, previous: bytes | None) -> None:
    """索引部署失败时恢复文件，使磁盘语料与活动索引保持一致。"""

    if previous is None:
        target.unlink(missing_ok=True)
        return
    restore_path = target.parent / f".{uuid.uuid4().hex}.restore"
    try:
        restore_path.write_bytes(previous)
        await asyncio.to_thread(os.replace, restore_path, target)
    finally:
        restore_path.unlink(missing_ok=True)


@router.get("/knowledge/manuals")
async def knowledge_manuals(
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> dict[str, object]:
    """列出已保存业务手册及当前活动知识索引。"""

    authorize(request, authorization, x_admin_token, "knowledge:read")
    docs_dir = Path(request.app.state.knowledge_docs_dir)
    documents = (
        [
            manual_metadata(path)
            for path in sorted(docs_dir.iterdir())
            if path.is_file() and path.suffix.lower() in SUPPORTED_MANUAL_EXTENSIONS
        ]
        if docs_dir.exists()
        else []
    )
    knowledge = request.app.state.knowledge
    index: dict[str, object] = {"available": False, "error": "知识库未配置"}
    if isinstance(knowledge, ManageableKnowledgeBase):
        try:
            index = {"available": True, **await knowledge.status()}
        except Exception:
            index = {"available": False, "error": "无法读取知识索引状态"}
    return {"documents": documents, "index": index}


@router.put("/knowledge/manuals")
async def upload_knowledge_manual(
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
    x_manual_filename: str = Header(default=""),
) -> dict[str, object]:
    """原子替换业务手册，并在成功构建新索引后切换活动知识库。"""

    principal = authorize(
        request, authorization, x_admin_token, "knowledge:write"
    )
    manager = knowledge_manager(request)
    target = manual_path(request, x_manual_filename)
    chunks: list[bytes] = []
    total_size = 0
    async for chunk in request.stream():
        total_size += len(chunk)
        if total_size > MAX_MANUAL_SIZE:
            raise HTTPException(status_code=413, detail="单个手册不能超过 50 MB")
        chunks.append(chunk)
    content = b"".join(chunks)
    state: StateManager = request.app.state.state_manager
    try:
        validate_manual_content(target.name, content)
    except ValueError as exc:
        # 只记录拒绝原因和元数据，不把潜在投毒正文写入审计库。
        await asyncio.to_thread(
            state.audit,
            "knowledge-manual",
            "knowledge_manual_rejected",
            {
                "operator": principal.subject,
                "filename": target.name,
                "size": total_size,
                "reason": str(exc),
            },
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    lock = request.app.state.knowledge_update_lock
    async with lock:
        previous = await asyncio.to_thread(target.read_bytes) if target.exists() else None
        pending = target.parent / f".{uuid.uuid4().hex}.pending"
        try:
            await asyncio.to_thread(pending.write_bytes, content)
            await asyncio.to_thread(os.replace, pending, target)
            deployment = await manager.deploy()
        except Exception as exc:
            pending.unlink(missing_ok=True)
            await restore_manual(target, previous)
            await asyncio.to_thread(
                state.audit,
                "knowledge-manual",
                "knowledge_manual_update_failed",
                {
                    "operator": principal.subject,
                    "filename": target.name,
                    "size": total_size,
                    "replaced": previous is not None,
                },
            )
            raise HTTPException(
                status_code=503,
                detail="知识索引更新失败，手册已恢复到更新前版本",
            ) from exc

    await asyncio.to_thread(
        state.audit,
        "knowledge-manual",
        "knowledge_manual_updated",
        {
            "operator": principal.subject,
            "filename": target.name,
            "size": total_size,
            "replaced": previous is not None,
            "index_version": deployment.get("version"),
        },
    )
    return {
        "status": "updated",
        "document": manual_metadata(target),
        "replaced": previous is not None,
        "index": deployment,
    }


@router.get("/approvals")
async def approvals(
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> list[dict[str, object]]:
    """按创建时间倒序返回审批记录。"""

    authorize(request, authorization, x_admin_token, "approvals:read")
    state: StateManager = request.app.state.state_manager
    return await asyncio.to_thread(state.list_approvals)


@router.get("/skills")
async def runtime_skills(
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> list[dict[str, object]]:
    """返回当前实际装载的业务 Skill 版本与最小工具权限。"""

    authorize(request, authorization, x_admin_token, "audit:read")
    registry = request.app.state.skill_registry
    return [
        {
            "skill_id": manifest.skill_id,
            "version": manifest.version,
            "intent": manifest.intent.value,
            "agent": manifest.agent,
            "description": manifest.description,
            "allowed_tools": sorted(manifest.allowed_tools),
            "risk_level": manifest.risk_level,
            "requires_verified_stay": manifest.requires_verified_stay,
        }
        for manifest in registry.list()
    ]


@router.post("/approvals/{approval_id}")
async def decide(
    approval_id: str,
    decision: ApprovalDecision,
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> dict[str, str | None]:
    """原子写入审批决定；批准时仅入队，不在请求线程调用业务系统。"""

    principal = authorize(
        request, authorization, x_admin_token, "approvals:write"
    )
    state: StateManager = request.app.state.state_manager
    # JWT 模式下操作人只能来自令牌，防止客户端伪造审批人。
    operator = (
        decision.operator
        if principal.authentication_method == "legacy-token" and decision.operator
        else principal.subject
    )
    decided, execution_id = await asyncio.to_thread(
        state.decide_and_enqueue,
        approval_id,
        decision.decision,
        decision.reason,
        operator,
        request.app.state.settings.tool_max_attempts,
    )
    if not decided:
        raise HTTPException(status_code=409, detail="approval not pending or not found")
    await asyncio.to_thread(
        state.audit,
        approval_id,
        "approval_decided",
        {
            "decision": decision.decision,
            "operator": operator,
            "execution_id": execution_id,
            "authentication_method": principal.authentication_method,
        },
    )
    return {
        "status": decision.decision,
        "execution": "queued" if execution_id else "not_applicable",
        "execution_id": execution_id,
    }


@router.get("/audit")
async def audit(
    request: Request,
    limit: int = 100,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> list[dict[str, object]]:
    """读取已脱敏审计事件，并限制单次返回数量。"""

    authorize(request, authorization, x_admin_token, "audit:read")
    state: StateManager = request.app.state.state_manager
    return await asyncio.to_thread(state.audit_events, max(1, min(limit, 500)))


@router.get("/executions")
async def executions(
    request: Request,
    limit: int = 100,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> list[dict[str, object]]:
    """查询审批后动作的执行状态和外部结果。"""

    authorize(request, authorization, x_admin_token, "executions:read")
    state: StateManager = request.app.state.state_manager
    return await asyncio.to_thread(state.list_executions, max(1, min(limit, 500)))


@router.get("/service-tasks")
async def service_tasks(
    request: Request,
    limit: int = 100,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> list[dict[str, object]]:
    """查询客房、设施、投诉和接送等普通服务任务。"""

    authorize(request, authorization, x_admin_token, "tasks:read")
    state: StateManager = request.app.state.state_manager
    return await asyncio.to_thread(state.list_service_tasks, max(1, min(limit, 500)))


@router.get("/revenue/events")
async def revenue_events(
    request: Request,
    limit: int = 100,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> list[dict[str, object]]:
    """返回经过来源过滤和本地相关性评估的未来事件。"""

    authorize(request, authorization, x_admin_token, "revenue:read")
    state: StateManager = request.app.state.state_manager
    return await asyncio.to_thread(state.list_market_events, max(1, min(limit, 500)))


@router.get("/revenue/recommendations")
async def revenue_recommendations(
    request: Request,
    limit: int = 200,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> list[dict[str, object]]:
    """返回尚未自动发布的逐日、逐房型价格建议。"""

    authorize(request, authorization, x_admin_token, "revenue:read")
    state: StateManager = request.app.state.state_manager
    return await asyncio.to_thread(
        state.list_price_recommendations, max(1, min(limit, 500))
    )


@router.post("/revenue/scan")
async def scan_revenue_events(
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> dict[str, object]:
    """立即执行一次联网事件扫描；所有建议仍需经理人工判断。"""

    principal = authorize(
        request, authorization, x_admin_token, "revenue:write"
    )
    service = request.app.state.event_intelligence
    state: StateManager = request.app.state.state_manager
    try:
        result: dict[str, object] = await service.scan()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        await asyncio.to_thread(
            state.audit,
            "event-intelligence",
            "event_scan_failed",
            {
                "operator": principal.subject,
                "error_type": type(exc).__name__,
            },
        )
        raise HTTPException(
            status_code=503,
            detail="热点扫描失败，请稍后重试并查看审计记录",
        ) from exc
    await asyncio.to_thread(
        state.audit,
        "event-intelligence",
        "event_scan_requested",
        {"operator": principal.subject},
    )
    return result


@router.put("/revenue/recommendations/{recommendation_id}")
async def update_revenue_recommendation(
    recommendation_id: str,
    update: PriceRecommendationUpdate,
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> dict[str, object]:
    """人工修改建议价；修改后的记录重新进入待发布状态。"""

    principal = authorize(
        request, authorization, x_admin_token, "revenue:write"
    )
    service = request.app.state.event_intelligence
    try:
        result: dict[str, object] = await asyncio.to_thread(
            service.update_recommendation,
            recommendation_id,
            update.suggested_rate,
            operator=principal.subject,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return result


@router.post("/revenue/recommendations/publish")
async def publish_revenue_recommendations(
    publication: PublishRecommendationsRequest,
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> dict[str, object]:
    """将经理明确确认的建议批量发布到当前 PMS 适配器。"""

    principal = authorize(
        request, authorization, x_admin_token, "revenue:write"
    )
    service = request.app.state.event_intelligence
    try:
        result: dict[str, object] = await service.publish_recommendations(
            publication.recommendation_ids,
            operator=principal.subject,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return result


@router.post("/executions/{execution_id}/retry")
async def retry_execution(
    execution_id: str,
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> dict[str, str]:
    """仅允许失败任务重新排队，避免重复执行成功任务。"""

    authorize(request, authorization, x_admin_token, "executions:write")
    state: StateManager = request.app.state.state_manager
    if not await asyncio.to_thread(state.retry_execution, execution_id):
        raise HTTPException(status_code=409, detail="execution is not retryable")
    return {"status": "queued", "execution_id": execution_id}


@router.delete("/guest-memory/{guest_id}")
async def delete_guest_memory(
    guest_id: str,
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> dict[str, str]:
    """按住客标识清除长期画像，并记录删除操作人。"""

    principal = authorize(
        request, authorization, x_admin_token, "memory:delete"
    )
    memory: MemoryManager = request.app.state.memory
    deleted = await memory.delete_guest(guest_id)
    state: StateManager = request.app.state.state_manager
    await asyncio.to_thread(
        state.audit,
        guest_id,
        "guest_memory_deleted",
        {"operator": principal.subject, "deleted": deleted},
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="guest memory not found")
    return {"status": "deleted", "guest_id": guest_id}


@router.get("/settings/retention")
async def retention_policy(
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> dict[str, int]:
    """读取当前脱敏对话保留策略。"""

    authorize(request, authorization, x_admin_token, "settings:read")
    state: StateManager = request.app.state.state_manager
    configured = await asyncio.to_thread(
        state.get_setting, "conversation_retention_days"
    )
    return {
        "conversation_retention_days": int(
            configured or request.app.state.settings.conversation_retention_days
        ),
        "post_stay_memory_days": request.app.state.settings.post_stay_memory_days,
    }


@router.put("/settings/retention")
async def update_retention_policy(
    policy: RetentionPolicyUpdate,
    request: Request,
    authorization: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> dict[str, int]:
    """更新脱敏对话最长保留天数，并写入审计。"""

    principal = authorize(
        request, authorization, x_admin_token, "settings:write"
    )
    state: StateManager = request.app.state.state_manager
    await asyncio.to_thread(
        state.put_setting,
        "conversation_retention_days",
        str(policy.conversation_retention_days),
        principal.subject,
    )
    await asyncio.to_thread(
        state.audit,
        "system-settings",
        "retention_policy_updated",
        {
            "operator": principal.subject,
            "conversation_retention_days": policy.conversation_retention_days,
        },
    )
    return {
        "conversation_retention_days": policy.conversation_retention_days,
        "post_stay_memory_days": request.app.state.settings.post_stay_memory_days,
    }
