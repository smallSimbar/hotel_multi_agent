"""OTA 订单查询模拟适配器。"""

from __future__ import annotations

from typing import Any


async def query_ota_order(payload: dict[str, Any]) -> dict[str, Any]:
    """明确返回未连接真实 OTA，防止上层误判已查询订单。"""

    return {
        "simulated": True,
        "source": "ota_simulator",
        "found": False,
        "message": "当前未连接真实 OTA，模拟数据中没有匹配订单。",
        "request": payload,
    }
