"""验证运行时业务 Skill 的版本、审计元数据与工具最小权限。"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.core.state_manager import Intent
from app.skills import activate_skill, skill_registry


def test_skill_registry_covers_every_routable_intent() -> None:
    manifests = skill_registry.list()

    assert {manifest.intent for manifest in manifests} == set(Intent)
    assert len({(manifest.skill_id, manifest.version) for manifest in manifests}) == len(
        manifests
    )


def test_skill_metadata_is_returned_and_audited(
    client: TestClient,
    admin_headers: dict[str, str],
) -> None:
    response = client.post(
        "/api/v1/chat",
        json={
            "message": "现在几点钟",
            "idempotency_key": "skill-metadata-0001",
            "context": {},
        },
    )

    result = response.json()["results"][0]
    assert result["skill_id"] == "hotel.faq.answer"
    assert result["skill_version"] == "1.0.0"
    audit = client.get("/api/v1/admin/audit", headers=admin_headers).json()
    completed = next(item for item in audit if item["event_type"] == "request_completed")
    assert completed["detail"]["skills"] == ["hotel.faq.answer@1.0.0"]


def test_admin_can_inspect_loaded_skill_permissions(
    client: TestClient,
    admin_headers: dict[str, str],
) -> None:
    response = client.get("/api/v1/admin/skills", headers=admin_headers)

    assert response.status_code == 200
    room_service = next(
        item for item in response.json() if item["intent"] == "room_service"
    )
    assert room_service["allowed_tools"] == ["create_work_order"]
    assert room_service["requires_verified_stay"] is True


def test_active_skill_cannot_call_tool_outside_allowlist(client: TestClient) -> None:
    invoice_skill = skill_registry.resolve(Intent.INVOICE)

    with activate_skill(invoice_skill), pytest.raises(PermissionError):
        asyncio.run(
            client.app.state.tools.call(
                "create_work_order",
                {"category": "room_service", "message": "越权测试"},
            )
        )

    assert client.app.state.tools.calls == []
