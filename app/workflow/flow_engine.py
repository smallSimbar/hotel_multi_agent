"""对话流程入口：负责幂等、审计、记忆增强、状态聚合和降级。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from app.core.human_check import redact_pii
from app.core.observability import MetricsRegistry, get_request_id
from app.core.state_manager import (
    AgentResult,
    ChatRequest,
    ChatResponse,
    Intent,
    ResultStatus,
    StateManager,
)
from app.memory import MemoryManager


class IdempotencyConflictError(ValueError):
    """同一会话重复使用幂等键但请求内容不一致。"""


class FlowEngine:
    """在 LangGraph 外围提供与业务无关的可靠性控制。"""

    def __init__(
        self,
        graph: Any,
        state: StateManager,
        memory: MemoryManager,
        metrics: MetricsRegistry | None = None,
    ) -> None:
        self.graph = graph
        self.state = state
        self.memory = memory
        self.metrics = metrics
        self._idempotency_locks: dict[str, asyncio.Lock] = {}
        self._idempotency_users: dict[str, int] = {}
        self._idempotency_guard = asyncio.Lock()

    @staticmethod
    def _idempotency_scope(request: ChatRequest) -> str:
        """将幂等键绑定到服务端会话，避免不同住客之间互相命中缓存。"""

        digest = hashlib.sha256(
            f"{request.session_id}\0{request.idempotency_key}".encode()
        ).hexdigest()
        return f"chat:{digest}"

    @staticmethod
    def _request_fingerprint(request: ChatRequest) -> str:
        """记录请求语义摘要，用于拒绝同键不同载荷。"""

        canonical = json.dumps(
            {"message": request.message, "context": request.context},
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @asynccontextmanager
    async def _idempotency_lock(self, key: str) -> AsyncIterator[None]:
        """串行化单进程内的同键请求，并在无人等待时回收锁对象。"""

        async with self._idempotency_guard:
            lock = self._idempotency_locks.setdefault(key, asyncio.Lock())
            self._idempotency_users[key] = self._idempotency_users.get(key, 0) + 1
        acquired = False
        try:
            await lock.acquire()
            acquired = True
            yield
        finally:
            if acquired:
                lock.release()
            async with self._idempotency_guard:
                users = self._idempotency_users[key] - 1
                if users:
                    self._idempotency_users[key] = users
                else:
                    self._idempotency_users.pop(key, None)
                    self._idempotency_locks.pop(key, None)

    async def _get_cached_response(
        self,
        key: str,
        fingerprint: str,
    ) -> ChatResponse | None:
        """读取带载荷摘要的缓存；同键不同请求返回明确冲突。"""

        cached = await asyncio.to_thread(self.state.get_idempotent, key)
        if cached is None:
            return None
        if cached.get("fingerprint") != fingerprint:
            raise IdempotencyConflictError("幂等键已被当前会话中的其他请求使用")
        response = cached.get("response")
        if not isinstance(response, dict):
            raise RuntimeError("idempotency cache contains an invalid response")
        return ChatResponse.model_validate(response)

    async def validate_idempotency(self, request: ChatRequest) -> ChatResponse | None:
        """供流式接口在发送响应头前检查已完成请求的冲突或缓存。"""

        return await self._get_cached_response(
            self._idempotency_scope(request),
            self._request_fingerprint(request),
        )

    async def handle(self, request: ChatRequest) -> ChatResponse:
        """处理单次对话，并保证相同幂等键返回相同结果。"""

        scope = self._idempotency_scope(request)
        fingerprint = self._request_fingerprint(request)
        async with self._idempotency_lock(scope):
            cached = await self._get_cached_response(scope, fingerprint)
            if cached is not None:
                return cached
            return await self._execute(request, scope, fingerprint)

    async def _execute(
        self,
        request: ChatRequest,
        idempotency_scope: str,
        fingerprint: str,
    ) -> ChatResponse:
        """执行首次请求；调用方必须已经持有该幂等作用域的锁。"""

        request_id = get_request_id() or uuid.uuid4().hex
        await asyncio.to_thread(
            self.state.audit,
            request_id,
            "request_received",
            {"session_id": request.session_id, "message": redact_pii(request.message)},
        )
        enriched_request = await self.memory.enrich(request)
        try:
            output = await self.graph.ainvoke(
                {"request": enriched_request, "request_id": request_id}
            )
            results = output["results"]
        except Exception as exc:
            await asyncio.to_thread(
                self.state.audit,
                request_id,
                "workflow_failed",
                {"error_type": type(exc).__name__},
            )
            results = [
                AgentResult(
                    intent=Intent.FAQ,
                    agent="flow_engine",
                    status=ResultStatus.DEGRADED,
                    message="千问模型或知识检索服务不可用；请检查 API Key 与 Qdrant。",
                )
            ]
        statuses = {item.status for item in results}
        # 多 Agent 聚合时采用最保守状态：审批和拒绝优先于普通完成。
        status = (
            ResultStatus.NEEDS_APPROVAL
            if ResultStatus.NEEDS_APPROVAL in statuses
            else ResultStatus.REFUSED
            if ResultStatus.REFUSED in statuses
            else ResultStatus.DEGRADED
            if ResultStatus.DEGRADED in statuses or not results
            else ResultStatus.COMPLETED
        )
        response = ChatResponse(
            request_id=request_id,
            session_id=request.session_id,
            status=status,
            results=results,
            human_handoff=status in {ResultStatus.NEEDS_APPROVAL, ResultStatus.REFUSED},
        )
        # 先持久化最终响应，再写完成审计，重复请求不会再次调用工具。
        await asyncio.to_thread(
            self.state.put_idempotent,
            idempotency_scope,
            {
                "fingerprint": fingerprint,
                "response": response.model_dump(mode="json"),
            },
        )
        await asyncio.to_thread(
            self.state.audit,
            request_id,
            "request_completed",
            {
                "status": status.value,
                "skills": [
                    f"{item.skill_id}@{item.skill_version}"
                    for item in results
                    if item.skill_id and item.skill_version
                ],
            },
        )
        if self.metrics:
            self.metrics.increment("workflow_results_total", status=status.value)
        await self.memory.remember(enriched_request, response)
        return response
