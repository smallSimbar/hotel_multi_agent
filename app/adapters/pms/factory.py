"""根据配置选择模拟 PMS 或真实 PMS。"""

from app.adapters.pms.base import PmsAdapter
from app.adapters.pms.http import HttpPmsAdapter
from app.adapters.pms.simulated import SimulatedPmsAdapter
from app.core.config import Settings


def build_pms_adapter(current: Settings) -> PmsAdapter:
    """创建 PMS 适配器，未知模式直接阻止应用启动。"""

    if current.pms_adapter == "simulated":
        return SimulatedPmsAdapter(current.pms_data_path)
    if current.pms_adapter == "http":
        return HttpPmsAdapter(
            current.pms_base_url,
            current.pms_api_key,
            timeout_seconds=current.tool_timeout_seconds,
        )
    raise RuntimeError(f"不支持的 HOTEL_PMS_ADAPTER：{current.pms_adapter}")
