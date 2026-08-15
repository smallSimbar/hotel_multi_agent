"""低风险酒店工具路由；PMS 查询由统一适配器提供。"""

from __future__ import annotations

import asyncio
from typing import Any

from app.adapters.pms import PmsAdapter
from app.core.human_check import redact_pii
from app.core.state_manager import StateManager
from app.skills import assert_tool_allowed
from app.tools.housekeeping_api import create_work_order
from app.tools.ota_api import query_ota_order
from app.tools.pay_api import preview_invoice
from app.tools.sms_notify import prepare_notification
from app.tools.time_api import get_current_time


class HotelTools:
    """统一分发 PMS 查询和酒店内部模拟业务工具。"""

    def __init__(self, pms: PmsAdapter, state: StateManager | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.pms = pms
        self.state = state

    async def call(
        self,
        name: str,
        payload: dict[str, Any],
        *,
        request_id: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """按白名单名称分发工具调用，并记录完整模拟调用参数。"""

        # 业务 Skill 激活时再叠加最小权限检查，静态工具名称白名单仍作为第一层边界。
        assert_tool_allowed(name)
        handlers = {
            "query_room_availability": self.pms.search_availability,
            "verify_guest": self.pms.verify_guest,
            "get_reservation": self.pms.get_reservation,
            "get_stay": self.pms.get_stay,
            "get_room_status": self.pms.get_room_status,
            "get_guest_folio": self.pms.get_guest_folio,
            "create_work_order": create_work_order,
            "preview_invoice": preview_invoice,
            "prepare_notification": prepare_notification,
            "query_ota_order": query_ota_order,
            "get_current_time": get_current_time,
        }
        if name not in handlers:
            raise ValueError(f"未知工具：{name}")
        self.calls.append({"name": name, "payload": payload})
        result = await handlers[name](payload)
        if name == "create_work_order" and self.state:
            stored_payload = {
                key: redact_pii(str(value)) if key == "message" else value
                for key, value in payload.items()
                if key != "memory_context"
            }
            # 服务工单持久化使用同步驱动，不能占用 Agent 所在事件循环。
            await asyncio.to_thread(
                self.state.create_service_task,
                task_id=str(result["work_order_id"]),
                request_id=request_id or "",
                session_id=session_id or "",
                category=str(payload.get("category", "room_service")),
                summary=redact_pii(str(payload.get("message", ""))),
                status=str(result.get("status", "created")),
                payload=stored_payload,
            )
        return result
