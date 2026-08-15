"""审批后动作的适配器契约与可靠执行器。"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

import httpx

from app.core.human_check import APPROVABLE_ACTIONS, RiskAction
from app.core.observability import MetricsRegistry
from app.core.state_manager import ExecutionStatus, StateManager


class ApprovedActionAdapter(Protocol):
    """所有真实或模拟业务适配器必须实现的统一接口。"""

    async def execute(
        self,
        action: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str,
    ) -> dict[str, Any]: ...


class SimulatedActionAdapter:
    """模拟审批后动作：记录执行结果，但不调用真实资金或订单系统。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def execute(
        self,
        action: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str,
    ) -> dict[str, Any]:
        if action not in {item.value for item in APPROVABLE_ACTIONS}:
            raise ValueError(f"action is not approved for execution: {action}")
        call = {
            "action": action,
            "payload": payload,
            "idempotency_key": idempotency_key,
        }
        self.calls.append(call)
        return {
            "simulated": True,
            "source": "approved_action_simulator",
            "executed": True,
            "action": RiskAction(action).value,
            "idempotency_key": idempotency_key,
        }


class HttpActionAdapter:
    """通过 HTTPS 调用外部业务网关，并传递稳定的幂等键。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    async def execute(
        self,
        action: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """调用受白名单约束的动作，并校验网关返回外部业务引用。"""

        if action not in {item.value for item in APPROVABLE_ACTIONS}:
            raise ValueError(f"action is not approved for execution: {action}")
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds,
            transport=self.transport,
        ) as client:
            response = await client.post(
                f"{self.base_url}/v1/actions/{action}",
                json=payload,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Idempotency-Key": idempotency_key,
                },
            )
            response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or not result.get("external_reference"):
            raise ValueError("action adapter response is missing external_reference")
        return result


class ActionExecutor:
    """认领持久化任务，执行有限重试，并回写最终状态和审计。"""

    def __init__(
        self,
        state: StateManager,
        adapter: ApprovedActionAdapter,
        *,
        retry_delay_seconds: float = 0,
        metrics: MetricsRegistry | None = None,
    ) -> None:
        self.state = state
        self.adapter = adapter
        self.retry_delay_seconds = retry_delay_seconds
        self.metrics = metrics

    async def run_job(self, execution_id: str) -> None:
        """运行单个任务；并发认领失败时说明任务已被其他执行器处理。"""

        while True:
            # 状态仓库使用同步驱动，Worker 的事件循环不能直接执行数据库 I/O。
            job = await asyncio.to_thread(self.state.claim_execution, execution_id)
            if job is None:
                return
            lease_token = str(job["lease_token"])
            await asyncio.to_thread(
                self.state.audit,
                job["request_id"],
                "execution_started",
                {
                    "execution_id": execution_id,
                    "approval_id": job["approval_id"],
                    "attempt": job["attempts"],
                },
            )
            try:
                # 新审批只传 parameters；兼容早期任务时才回退到完整载荷。
                parameters = job["payload"].get("parameters")
                adapter_payload = (
                    parameters if isinstance(parameters, dict) else job["payload"]
                )
                result = await self.adapter.execute(
                    job["action"],
                    adapter_payload,
                    idempotency_key=execution_id,
                )
            except Exception as exc:
                failure_recorded = await asyncio.to_thread(
                    self.state.fail_execution,
                    execution_id,
                    type(exc).__name__,
                    lease_token,
                )
                if not failure_recorded:
                    # 旧租约失败结果不得污染已经被其他 Worker 接管的任务。
                    return
                failed = await asyncio.to_thread(self.state.get_execution, execution_id)
                await asyncio.to_thread(
                    self.state.audit,
                    job["request_id"],
                    "execution_failed",
                    {
                        "execution_id": execution_id,
                        "attempt": job["attempts"],
                        "error_type": type(exc).__name__,
                        "terminal": bool(
                            failed and failed["status"] == ExecutionStatus.FAILED
                        ),
                    },
                )
                if failed and failed["status"] == ExecutionStatus.QUEUED:
                    if self.metrics:
                        self.metrics.increment(
                            "execution_retries_total", action=job["action"]
                        )
                    if self.retry_delay_seconds:
                        await asyncio.sleep(self.retry_delay_seconds)
                    continue
                return
            completed = await asyncio.to_thread(
                self.state.complete_execution,
                execution_id,
                result,
                lease_token,
            )
            if not completed:
                # 租约已被回收时忽略迟到结果，由新租约持有者决定最终状态。
                return
            if self.metrics:
                self.metrics.increment(
                    "execution_results_total",
                    action=job["action"],
                    status="succeeded",
                )
            await asyncio.to_thread(
                self.state.audit,
                job["request_id"],
                "execution_succeeded",
                {"execution_id": execution_id, "approval_id": job["approval_id"]},
            )
            return
