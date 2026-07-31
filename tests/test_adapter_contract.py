"""验证外部 HTTP 动作适配器的路径、鉴权和幂等契约。"""

from __future__ import annotations

import asyncio
import json

import httpx

from app.execution import HttpActionAdapter


def test_http_action_adapter_contract_and_idempotency_header() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["authorization"] = request.headers["Authorization"]
        captured["idempotency"] = request.headers["Idempotency-Key"]
        captured["payload"] = request.content.decode()
        return httpx.Response(200, json={"external_reference": "PMS-9001"})

    adapter = HttpActionAdapter(
        "https://pms.example.test",
        "adapter-secret",
        timeout_seconds=1,
        transport=httpx.MockTransport(handler),
    )
    result = asyncio.run(
        adapter.execute(
            "cancel_order",
            {"order_id": "ORDER-7"},
            idempotency_key="execution-0001",
        )
    )

    assert captured["path"] == "/v1/actions/cancel_order"
    assert captured["authorization"] == "Bearer adapter-secret"
    assert captured["idempotency"] == "execution-0001"
    assert json.loads(captured["payload"]) == {"order_id": "ORDER-7"}
    assert result["external_reference"] == "PMS-9001"
