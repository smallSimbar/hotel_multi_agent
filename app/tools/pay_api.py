"""发票和支付相关的只读模拟预览。"""

from __future__ import annotations

from typing import Any


async def preview_invoice(payload: dict[str, Any]) -> dict[str, Any]:
    """生成开票资料预览，绝不触发支付、退款或正式开票。"""

    return {
        "simulated": True,
        "source": "invoice_preview_simulator",
        "execution": "not_executed",
        "message": "仅生成开票资料预览，不开票、不退款、不发起支付。",
        "request": payload,
    }
