"""对话流程入口：负责幂等、审计、记忆增强、状态聚合和降级。"""

from __future__ import annotations

import uuid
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

    async def handle(self, request: ChatRequest) -> ChatResponse:
        """处理单次对话，并保证相同幂等键返回相同结果。"""

        cached = self.state.get_idempotent(request.idempotency_key)
        if cached:
            return ChatResponse.model_validate(cached)
        request_id = get_request_id() or uuid.uuid4().hex
        self.state.audit(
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
            self.state.audit(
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
        self.state.put_idempotent(request.idempotency_key, response.model_dump(mode="json"))
        self.state.audit(request_id, "request_completed", {"status": status.value})
        if self.metrics:
            self.metrics.increment("workflow_results_total", status=status.value)
        await self.memory.remember(enriched_request, response)
        return response
