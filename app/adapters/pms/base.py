"""PMS 适配器稳定契约，隔离不同供应商的字段和接口差异。"""

from __future__ import annotations

from typing import Any, Protocol


class PmsAdapter(Protocol):
    """Agent 和业务服务允许调用的 PMS 最小能力集合。"""

    mode: str

    async def health(self) -> bool:
        """检查当前 PMS 数据源是否可用。"""

    async def search_availability(self, payload: dict[str, Any]) -> dict[str, Any]:
        """查询指定日期范围内的可售房型。"""

    async def verify_guest(self, payload: dict[str, Any]) -> dict[str, Any]:
        """核验住客、房间和当前入住关系。"""

    async def get_reservation(self, payload: dict[str, Any]) -> dict[str, Any]:
        """按预订编号读取标准化预订信息。"""

    async def get_stay(self, payload: dict[str, Any]) -> dict[str, Any]:
        """读取当前或指定入住记录。"""

    async def get_room_status(self, payload: dict[str, Any]) -> dict[str, Any]:
        """读取前台房态、清洁状态和停用状态。"""

    async def get_guest_folio(self, payload: dict[str, Any]) -> dict[str, Any]:
        """读取标准化账单及计算后的余额。"""

    async def get_demand_snapshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        """按入住日和房型读取总库存、在手预订、入住率与基准价。"""

    async def update_room_rates(self, payload: dict[str, Any]) -> dict[str, Any]:
        """幂等发布逐日房型价格，并返回 PMS 业务回执。"""
