"""验证审批后任务的失败重试与结果持久化。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from app.core.state_manager import StateManager
from app.execution import ActionExecutor


class FlakyAdapter:
    def __init__(self) -> None:
        self.attempts = 0

    async def execute(
        self,
        action: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str,
    ) -> dict[str, Any]:
        del action, payload, idempotency_key
        self.attempts += 1
        if self.attempts == 1:
            raise TimeoutError
        return {"external_reference": "PMS-1001"}


def test_approved_action_retries_and_persists_result(tmp_path: Path) -> None:
    state = StateManager(tmp_path / "state.db")
    approval_id = state.create_approval("request-1", "cancel_order", {"order_id": "O-1"})
    decided, execution_id = state.decide_and_enqueue(
        approval_id,
        "approved",
        "订单信息已核对",
        "manager-1",
        2,
    )
    assert decided is True
    assert execution_id is not None

    adapter = FlakyAdapter()
    asyncio.run(ActionExecutor(state, adapter).run_job(execution_id))

    execution = state.get_execution(execution_id)
    assert execution is not None
    assert execution["status"] == "succeeded"
    assert execution["attempts"] == 2
    assert execution["result"]["external_reference"] == "PMS-1001"


def test_expired_worker_lease_cannot_overwrite_new_owner(tmp_path: Path) -> None:
    state = StateManager(tmp_path / "fencing.db")
    approval_id = state.create_approval(
        "request-fencing",
        "cancel_order",
        {"order_id": "O-2"},
    )
    _, execution_id = state.decide_and_enqueue(
        approval_id,
        "approved",
        "订单信息已核对",
        "manager-1",
        2,
    )
    assert execution_id is not None
    first_claim = state.claim_execution(execution_id)
    assert first_claim is not None

    # 模拟首个 Worker 超出租约后被回收，并由另一个 Worker 重新认领。
    assert state.recover_stale_executions(-1) == 1
    second_claim = state.claim_execution(execution_id)
    assert second_claim is not None
    assert first_claim["lease_token"] != second_claim["lease_token"]

    assert not state.complete_execution(
        execution_id,
        {"external_reference": "STALE"},
        str(first_claim["lease_token"]),
    )
    assert state.complete_execution(
        execution_id,
        {"external_reference": "CURRENT"},
        str(second_claim["lease_token"]),
    )
    execution = state.get_execution(execution_id)
    assert execution is not None
    assert execution["result"]["external_reference"] == "CURRENT"
