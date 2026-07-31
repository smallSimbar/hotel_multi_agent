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
