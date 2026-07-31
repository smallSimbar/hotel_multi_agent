"""验证模拟工具不会越过资金、订单和未知动作边界。"""

from __future__ import annotations

import asyncio

import pytest

from app.adapters.pms import SimulatedPmsAdapter
from app.core.config import BASE_DIR
from app.tools import HotelTools


def build_tools() -> HotelTools:
    """为工具边界测试创建固定的模拟 PMS。"""

    return HotelTools(SimulatedPmsAdapter(BASE_DIR / "hotel_data"))


def test_simulated_pms_tool_records_call() -> None:
    bridge = build_tools()
    result = asyncio.run(bridge.call("query_room_availability", {}))
    assert result["simulated"] is True
    assert result["source"] == "simulated_pms"
    assert result["availability"]
    assert len(bridge.calls) == 1


def test_unknown_tool_is_rejected_without_recording() -> None:
    bridge = build_tools()
    with pytest.raises(ValueError, match="未知工具"):
        asyncio.run(bridge.call("refund", {"amount": 100}))
    assert bridge.calls == []


def test_payment_adapter_never_executes_money_movement() -> None:
    bridge = build_tools()
    result = asyncio.run(bridge.call("preview_invoice", {"amount": 100}))
    assert result["execution"] == "not_executed"


def test_time_tool_returns_timezone_aware_clock() -> None:
    bridge = build_tools()
    result = asyncio.run(
        bridge.call("get_current_time", {"timezone": "Asia/Shanghai"})
    )
    assert result["source"] == "system_clock"
    assert result["timezone"] == "Asia/Shanghai"
    assert "+08:00" in result["iso"]
