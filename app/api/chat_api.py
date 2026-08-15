"""面向住客的对话 API。"""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.adapters.pms import PmsAdapter
from app.core.guest_auth import (
    GUEST_SESSION_COOKIE,
    GuestAuthenticationError,
    GuestChatRequest,
    GuestPrincipal,
    GuestSessionAuthenticator,
    GuestSessionRequest,
    GuestSessionResponse,
    GuestVerificationRateLimiter,
    GuestVerificationRateLimitError,
)
from app.core.state_manager import ChatRequest, ChatResponse
from app.memory import MemoryManager
from app.workflow.flow_engine import FlowEngine, IdempotencyConflictError

router = APIRouter(prefix="/api/v1", tags=["chat"])


def _authenticate_guest(
    request: Request,
    authorization: str | None,
) -> GuestPrincipal:
    """优先读取显式 Bearer，并回退到浏览器的 HttpOnly Cookie。"""

    authenticator: GuestSessionAuthenticator = request.app.state.guest_authenticator
    credential = authorization or request.cookies.get(GUEST_SESSION_COOKIE)
    try:
        return authenticator.authenticate(credential)
    except GuestAuthenticationError as exc:
        raise HTTPException(
            status_code=401,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def _set_guest_cookie(
    response: Response,
    request: Request,
    token: str,
    authenticator: GuestSessionAuthenticator,
) -> None:
    """浏览器凭据禁止 JavaScript 读取，并限制跨站请求自动携带。"""

    settings = request.app.state.settings
    response.set_cookie(
        GUEST_SESSION_COOKIE,
        token,
        max_age=authenticator.ttl_seconds,
        httponly=True,
        secure=settings.environment == "production",
        samesite="strict",
        path="/api/v1",
    )


def _session_response(
    authenticator: GuestSessionAuthenticator,
    token: str,
    principal: GuestPrincipal,
) -> GuestSessionResponse:
    return GuestSessionResponse(
        access_token=token,
        expires_at=authenticator.expires_at(principal),
        session_id=principal.session_id,
        simulated=principal.simulated,
    )


def _issue_session(
    *,
    request: Request,
    response: Response,
    guest_id: str,
    room_number: str,
    stay_id: str,
    memory_consent: bool,
    expected_check_out_at: str | None,
    simulated: bool,
) -> GuestSessionResponse:
    authenticator: GuestSessionAuthenticator = request.app.state.guest_authenticator
    token, principal = authenticator.issue(
        guest_id=guest_id,
        room_number=room_number,
        stay_id=stay_id,
        memory_consent=memory_consent,
        expected_check_out_at=expected_check_out_at,
        simulated=simulated,
    )
    _set_guest_cookie(response, request, token, authenticator)
    return _session_response(authenticator, token, principal)


async def _verify_current_stay(
    pms: PmsAdapter,
    guest_id: str,
    room_number: str,
) -> tuple[dict[str, Any], bool]:
    """核验 PMS 回包也与请求身份一致，防止适配器字段映射错误造成越权。"""

    verification = await pms.verify_guest(
        {"guest_id": guest_id, "room_number": room_number}
    )
    stay = verification.get("stay")
    if not verification.get("verified") or not isinstance(stay, dict):
        # 不暴露住客编号或房号究竟哪一项错误，降低枚举风险。
        raise HTTPException(status_code=401, detail="住客编号与当前在住房间不匹配")
    if stay.get("guest_id") != guest_id or stay.get("room_number") != room_number:
        raise HTTPException(status_code=503, detail="PMS 返回的入住身份不一致")
    return stay, bool(verification.get("simulated"))


@router.post("/guest/session", response_model=GuestSessionResponse)
async def create_guest_session(
    payload: GuestSessionRequest,
    request: Request,
    response: Response,
) -> GuestSessionResponse:
    """通过 PMS 当前入住关系核验住客，然后签发受限会话。"""

    limiter: GuestVerificationRateLimiter = request.app.state.guest_verification_limiter
    client_id = request.client.host if request.client else "unknown"
    try:
        limiter.check(client_id)
    except GuestVerificationRateLimitError as exc:
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"Retry-After": "60"},
        ) from exc
    pms: PmsAdapter = request.app.state.pms
    stay, simulated = await _verify_current_stay(
        pms,
        payload.guest_id,
        payload.room_number,
    )
    stay_id = stay.get("stay_id")
    if not isinstance(stay_id, str) or not stay_id:
        raise HTTPException(status_code=503, detail="PMS 未返回有效入住标识")
    expected_check_out_at = stay.get("expected_check_out_at")
    if expected_check_out_at is not None and not isinstance(expected_check_out_at, str):
        raise HTTPException(status_code=503, detail="PMS 返回的离店时间格式无效")
    return _issue_session(
        request=request,
        response=response,
        guest_id=payload.guest_id,
        room_number=payload.room_number,
        stay_id=stay_id,
        memory_consent=payload.memory_consent,
        expected_check_out_at=expected_check_out_at,
        simulated=simulated,
    )


@router.post("/guest/session/renew", response_model=GuestSessionResponse)
async def renew_guest_session(
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
) -> GuestSessionResponse:
    """基于已验证身份开启新对话，不要求浏览器重新暴露住客资料。"""

    principal = _authenticate_guest(request, authorization)
    # 续签前重新核验 PMS，防止已退房住客无限延长旧会话。
    pms: PmsAdapter = request.app.state.pms
    stay, simulated = await _verify_current_stay(
        pms,
        principal.guest_id,
        principal.room_number,
    )
    if stay.get("stay_id") != principal.stay_id:
        raise HTTPException(status_code=401, detail="入住记录已变化，请重新核验")
    expected_check_out_at = stay.get("expected_check_out_at")
    if expected_check_out_at is not None and not isinstance(expected_check_out_at, str):
        raise HTTPException(status_code=503, detail="PMS 返回的离店时间格式无效")
    return _issue_session(
        request=request,
        response=response,
        guest_id=principal.guest_id,
        room_number=principal.room_number,
        stay_id=principal.stay_id,
        memory_consent=principal.memory_consent,
        expected_check_out_at=expected_check_out_at,
        simulated=simulated,
    )


def _trusted_chat_request(payload: GuestChatRequest, principal: GuestPrincipal) -> ChatRequest:
    """把公开输入转换为内部请求，并由服务端覆盖全部身份字段。"""

    context: dict[str, str] = payload.context.model_dump(mode="json", exclude_none=True)
    context.update(
        {
            "guest_id": principal.guest_id,
            "room": principal.room_number,
            "stay_id": principal.stay_id,
        }
    )
    if principal.memory_consent:
        context["memory_consent"] = "granted"
    if principal.expected_check_out_at:
        # 住客查询日期与真实入住离店日分开保存，避免客户端延长记忆保留期。
        context["stay_check_out_date"] = principal.expected_check_out_at[:10]
    return ChatRequest(
        session_id=principal.session_id,
        message=payload.message,
        idempotency_key=payload.idempotency_key,
        context=context,
    )


@router.post("/chat", response_model=ChatResponse)
async def chat(
    payload: GuestChatRequest,
    request: Request,
    authorization: str | None = Header(default=None),
) -> ChatResponse:
    """认证住客并把可信对话请求交给统一流程引擎。"""

    engine: FlowEngine = request.app.state.engine
    principal = _authenticate_guest(request, authorization)
    try:
        return await engine.handle(_trusted_chat_request(payload, principal))
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/chat/history")
async def chat_history(
    request: Request,
    authorization: str | None = Header(default=None),
) -> list[dict[str, object]]:
    """仅返回凭据绑定的当前会话历史，不接受任意 session_id。"""

    principal = _authenticate_guest(request, authorization)
    memory: MemoryManager = request.app.state.memory
    return await memory.get_history(principal.session_id)


def _stream_event(event: str, data: object) -> bytes:
    """编码单条 NDJSON 事件，确保中文保持可读。"""

    return (
        json.dumps({"event": event, "data": data}, ensure_ascii=False) + "\n"
    ).encode()


@router.post("/chat/stream")
async def chat_stream(
    payload: GuestChatRequest,
    request: Request,
    authorization: str | None = Header(default=None),
) -> StreamingResponse:
    """认证住客后持续发送处理进度，并在完成时发送结构化响应。"""

    engine: FlowEngine = request.app.state.engine
    principal = _authenticate_guest(request, authorization)
    trusted_payload = _trusted_chat_request(payload, principal)
    try:
        # 流式响应一旦发送响应头便不能再改为 409，因此先检查已完成请求的冲突。
        await engine.validate_idempotency(trusted_payload)
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    async def events() -> AsyncIterator[bytes]:
        task = asyncio.create_task(engine.handle(trusted_payload))
        progress_messages = (
            "正在读取会话记忆",
            "正在识别需求",
            "Agent 正在调用酒店服务",
            "正在等待外部服务返回",
        )
        progress_index = 0
        response: ChatResponse | None = None
        try:
            while response is None:
                message = progress_messages[min(progress_index, len(progress_messages) - 1)]
                yield _stream_event("status", {"message": message})
                try:
                    response = await asyncio.wait_for(
                        asyncio.shield(task),
                        timeout=1.5,
                    )
                except TimeoutError:
                    progress_index += 1
        finally:
            if response is None and not task.done():
                task.cancel()
        # 当前模型网关返回完整结果；不伪造 token 增量，避免把逐字动画误称为模型流式输出。
        yield _stream_event("result", response.model_dump(mode="json"))

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
