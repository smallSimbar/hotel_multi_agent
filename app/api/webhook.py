"""Webhook 入口占位；当前只暴露接收端健康状态，不处理外部事件。"""

from fastapi import APIRouter

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


@router.get("/health")
async def webhook_health() -> dict[str, str]:
    """声明 Webhook 路由已加载，但仍处于只接收设计阶段。"""

    return {"status": "ready", "mode": "receive-only"}
