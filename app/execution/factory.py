"""根据配置创建审批后业务动作适配器。"""

from app.core.config import Settings
from app.execution.executor import (
    ApprovedActionAdapter,
    HttpActionAdapter,
    SimulatedActionAdapter,
)


def build_action_adapter(current: Settings) -> ApprovedActionAdapter:
    """选择模拟或 HTTPS 适配器，未知类型直接阻止进程启动。"""

    if current.action_adapter == "simulated":
        return SimulatedActionAdapter()
    if current.action_adapter == "http":
        return HttpActionAdapter(
            current.action_adapter_url,
            current.action_adapter_api_key,
            timeout_seconds=current.tool_timeout_seconds,
        )
    raise RuntimeError(f"不支持的 HOTEL_ACTION_ADAPTER：{current.action_adapter}")
