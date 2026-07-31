"""真实 PMS 的 HTTPS 适配器骨架。"""

from __future__ import annotations

from typing import Any

import httpx


class HttpPmsAdapter:
    """调用酒店 PMS 网关，并把供应商差异限制在适配器内部。"""

    mode = "http"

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

    async def _request(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds,
            transport=self.transport,
        ) as client:
            response = await client.post(
                f"{self.base_url}{path}",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise ValueError("PMS 网关必须返回 JSON 对象")
        return result

    async def health(self) -> bool:
        try:
            result = await self._request("/v1/pms/health", {})
            return result.get("status") == "ok"
        except Exception:
            return False

    async def search_availability(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("/v1/pms/availability/search", payload)

    async def verify_guest(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("/v1/pms/guests/verify", payload)

    async def get_reservation(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("/v1/pms/reservations/get", payload)

    async def get_stay(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("/v1/pms/stays/get", payload)

    async def get_room_status(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("/v1/pms/rooms/status", payload)

    async def get_guest_folio(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("/v1/pms/folios/get", payload)

    async def get_demand_snapshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("/v1/pms/revenue/demand-snapshot", payload)

    async def update_room_rates(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "/v1/pms/revenue/rates/update",
            payload,
            idempotency_key=str(payload.get("publish_id", "")),
        )
