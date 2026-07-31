"""PMS 统一接口、模拟实现与真实 HTTP 实现。"""

from app.adapters.pms.base import PmsAdapter
from app.adapters.pms.factory import build_pms_adapter
from app.adapters.pms.http import HttpPmsAdapter
from app.adapters.pms.simulated import SimulatedPmsAdapter

__all__ = [
    "HttpPmsAdapter",
    "PmsAdapter",
    "SimulatedPmsAdapter",
    "build_pms_adapter",
]
