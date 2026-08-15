"""可版本化业务 Skill 清单及每个异步任务的工具权限上下文。"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from app.core.state_manager import Intent

SkillRisk = Literal["read_only", "low", "medium"]
_active_allowed_tools: ContextVar[frozenset[str] | None] = ContextVar(
    "active_skill_allowed_tools",
    default=None,
)


@dataclass(frozen=True, slots=True)
class SkillManifest:
    """一项业务能力的稳定身份、版本和最小工具权限。"""

    skill_id: str
    version: str
    intent: Intent
    agent: str
    description: str
    allowed_tools: frozenset[str]
    risk_level: SkillRisk
    requires_verified_stay: bool = True


class SkillRegistry:
    """只读 Skill 注册表；启动时拒绝意图或标识重复。"""

    def __init__(self, manifests: tuple[SkillManifest, ...]) -> None:
        by_intent: dict[Intent, SkillManifest] = {}
        identifiers: set[tuple[str, str]] = set()
        for manifest in manifests:
            identity = (manifest.skill_id, manifest.version)
            if manifest.intent in by_intent:
                raise ValueError(f"重复 Skill 意图：{manifest.intent.value}")
            if identity in identifiers:
                raise ValueError(f"重复 Skill 版本：{manifest.skill_id}@{manifest.version}")
            by_intent[manifest.intent] = manifest
            identifiers.add(identity)
        missing = set(Intent) - set(by_intent)
        if missing:
            names = ", ".join(sorted(item.value for item in missing))
            raise ValueError(f"缺少业务 Skill：{names}")
        self._by_intent: Mapping[Intent, SkillManifest] = MappingProxyType(by_intent)

    def resolve(self, intent: Intent) -> SkillManifest:
        """按模型输出的受控意图解析确定版本的业务 Skill。"""

        return self._by_intent[intent]

    def list(self) -> tuple[SkillManifest, ...]:
        """按意图枚举顺序返回不可变清单，供诊断和审计使用。"""

        return tuple(self._by_intent[intent] for intent in Intent)


@contextmanager
def activate_skill(manifest: SkillManifest) -> Iterator[None]:
    """在当前异步任务中启用该 Skill 的最小工具白名单。"""

    token = _active_allowed_tools.set(manifest.allowed_tools)
    try:
        yield
    finally:
        _active_allowed_tools.reset(token)


def assert_tool_allowed(tool_name: str) -> None:
    """拒绝已激活 Skill 调用清单外工具；非工作流内部调用保持兼容。"""

    allowed_tools = _active_allowed_tools.get()
    if allowed_tools is not None and tool_name not in allowed_tools:
        raise PermissionError(f"当前业务 Skill 无权调用工具：{tool_name}")


skill_registry = SkillRegistry(
    (
        SkillManifest(
            skill_id="hotel.pms.availability",
            version="1.0.0",
            intent=Intent.PMS,
            agent="pms_agent",
            description="查询房态、参考价和可售库存，不修改预订。",
            allowed_tools=frozenset({"query_room_availability"}),
            risk_level="read_only",
        ),
        SkillManifest(
            skill_id="hotel.room-service.request",
            version="1.0.0",
            intent=Intent.ROOM_SERVICE,
            agent="room_service_agent",
            description="登记客房用品、清洁和房内服务工单。",
            allowed_tools=frozenset({"create_work_order"}),
            risk_level="low",
        ),
        SkillManifest(
            skill_id="hotel.facility.service",
            version="1.0.0",
            intent=Intent.FACILITY,
            agent="facility_agent",
            description="查询设施规则，并按明确动作词登记设施工单。",
            allowed_tools=frozenset({"knowledge.retrieve", "create_work_order"}),
            risk_level="low",
        ),
        SkillManifest(
            skill_id="hotel.complaint.intake",
            version="1.0.0",
            intent=Intent.COMPLAINT,
            agent="complaint_agent",
            description="登记普通投诉；退款和赔付由人工审批节点截断。",
            allowed_tools=frozenset({"create_work_order"}),
            risk_level="medium",
        ),
        SkillManifest(
            skill_id="hotel.invoice.preview",
            version="1.0.0",
            intent=Intent.INVOICE,
            agent="invoice_agent",
            description="预览发票资料要求，不开票、不付款、不红冲。",
            allowed_tools=frozenset({"preview_invoice"}),
            risk_level="read_only",
        ),
        SkillManifest(
            skill_id="hotel.faq.answer",
            version="1.0.0",
            intent=Intent.FAQ,
            agent="faq_rag_agent",
            description="基于系统时钟、网页来源或酒店知识回答一般问题。",
            allowed_tools=frozenset(
                {"get_current_time", "knowledge.retrieve", "qwen_web_search"}
            ),
            risk_level="read_only",
        ),
    )
)
