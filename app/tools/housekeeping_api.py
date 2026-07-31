"""客房与设施内部模拟工单适配器。"""

from __future__ import annotations

import uuid
from typing import Any


async def create_work_order(payload: dict[str, Any]) -> dict[str, Any]:
    """生成可追踪的本地工单编号，由本项目数据库持久化。"""

    return {
        "simulated": True,
        "source": "internal_task_simulator",
        "work_order_id": f"DEMO-{uuid.uuid4().hex[:8].upper()}",
        "status": "created",
        "request": payload,
    }
