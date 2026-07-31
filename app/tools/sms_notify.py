"""短信通知模拟适配器。"""

from __future__ import annotations

from typing import Any


async def prepare_notification(payload: dict[str, Any]) -> dict[str, Any]:
    """只准备通知内容，不向住客发送任何消息。"""

    return {
        "simulated": True,
        "source": "notification_simulator",
        "execution": "not_sent",
        "message": "通知已生成但未发送。",
        "request": payload,
    }
