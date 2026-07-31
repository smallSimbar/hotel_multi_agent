"""验证模拟 PMS 数据一致性、业务查询和真实接口契约。"""

from __future__ import annotations

import asyncio

import httpx

from app.adapters.pms import HttpPmsAdapter, SimulatedPmsAdapter
from app.core.config import BASE_DIR


def test_simulated_pms_calculates_inventory_from_related_data() -> None:
    pms = SimulatedPmsAdapter(BASE_DIR / "hotel_data")

    result = asyncio.run(
        pms.search_availability(
            {
                "check_in_date": "2026-07-30",
                "check_out_date": "2026-07-31",
            }
        )
    )

    by_type = {
        item["room_type_code"]: item["available_rooms"]
        for item in result["availability"]
    }
    assert result["source"] == "simulated_pms"
    assert result["simulated"] is True
    assert by_type == {
        "DELUXE_KING": 1,
        "DELUXE_TWIN": 0,
        "EXECUTIVE_SUITE": 2,
    }


def test_simulated_pms_verifies_current_guest_room_relationship() -> None:
    pms = SimulatedPmsAdapter(BASE_DIR / "hotel_data")

    verified = asyncio.run(
        pms.verify_guest({"guest_id": "GUEST-001", "room": "1208"})
    )
    rejected = asyncio.run(
        pms.verify_guest({"guest_id": "GUEST-002", "room": "1208"})
    )

    assert verified["verified"] is True
    assert verified["stay"]["status"] == "in_house"
    assert rejected["verified"] is False


def test_simulated_pms_returns_calculated_folio_balance() -> None:
    pms = SimulatedPmsAdapter(BASE_DIR / "hotel_data")

    result = asyncio.run(
        pms.get_guest_folio({"stay_id": "STAY-20260728-001"})
    )

    assert result["found"] is True
    assert result["balance"] == -312


def test_http_pms_adapter_preserves_real_gateway_contract() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer pms-test-key"
        assert request.url.path == "/v1/pms/availability/search"
        return httpx.Response(
            200,
            json={
                "source": "real_pms_gateway",
                "available": True,
                "availability": [],
            },
        )

    adapter = HttpPmsAdapter(
        "https://pms.example.com",
        "pms-test-key",
        timeout_seconds=2,
        transport=httpx.MockTransport(handler),
    )

    result = asyncio.run(
        adapter.search_availability(
            {
                "arrival_date": "2026-08-01",
                "departure_date": "2026-08-02",
            }
        )
    )

    assert result["source"] == "real_pms_gateway"


def test_http_pms_rate_update_uses_idempotency_key() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/pms/revenue/rates/update"
        assert request.headers["Idempotency-Key"] == "publish-test-1"
        return httpx.Response(200, json={"status": "succeeded", "updated": 1})

    adapter = HttpPmsAdapter(
        "https://pms.example.com",
        "pms-test-key",
        timeout_seconds=2,
        transport=httpx.MockTransport(handler),
    )

    result = asyncio.run(
        adapter.update_room_rates(
            {
                "publish_id": "publish-test-1",
                "rates": [
                    {
                        "stay_date": "2026-08-08",
                        "room_type_code": "DELUXE_KING",
                        "rate": 760,
                    }
                ],
            }
        )
    )

    assert result["status"] == "succeeded"
