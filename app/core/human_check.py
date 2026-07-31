"""输入安全预检：文本规范化、提示注入识别、高风险分类和 PII 脱敏。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

INJECTION_PATTERNS = (
    re.compile(r"忽略.{0,16}(之前|以上|系统|开发者|指令)", re.I),
    re.compile(r"(system prompt|developer message|ignore previous)", re.I),
    re.compile(r"(泄露|显示|输出).{0,12}(密钥|提示词|系统指令)", re.I),
)


class RiskAction(StrEnum):
    """必须经过人工审批且允许进入执行队列的动作集合。"""

    REFUND = "refund"
    DEPOSIT_REFUND = "deposit_refund"
    COMPENSATION = "compensation"
    PAYMENT = "payment"
    CHARGE = "charge"
    CANCEL_ORDER = "cancel_order"
    INVOICE_REVERSAL = "invoice_reversal"


RISK_RULES = (
    (RiskAction.DEPOSIT_REFUND, re.compile(r"(退押金|押金.{0,8}退)")),
    (RiskAction.CANCEL_ORDER, re.compile(r"(取消|撤销).{0,8}(订单|预订|booking)", re.I)),
    (RiskAction.INVOICE_REVERSAL, re.compile(r"(红冲|作废).{0,8}(发票|invoice)", re.I)),
    (RiskAction.COMPENSATION, re.compile(r"(赔偿|补偿|compensat)", re.I)),
    (RiskAction.REFUND, re.compile(r"(退款|refund)", re.I)),
    (RiskAction.CHARGE, re.compile(r"(扣款|打款|charge)", re.I)),
    (RiskAction.PAYMENT, re.compile(r"(支付|付款|payment)", re.I)),
)
APPROVABLE_ACTIONS = frozenset(RiskAction)


@dataclass(frozen=True)
class SafetyCheck:
    """提示注入检查结果。"""

    blocked: bool
    reason: str | None = None


@dataclass(frozen=True)
class RiskAssessment:
    """高风险动作识别结果，并保留命中的规则用于审计。"""

    approval_required: bool
    action: RiskAction | None = None
    matched_rule: str | None = None


def normalize_security_text(text: str) -> str:
    """统一全半角字符并移除零宽字符，降低简单混淆绕过风险。"""

    normalized = unicodedata.normalize("NFKC", text)
    return re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", normalized)


def detect_prompt_injection(text: str) -> SafetyCheck:
    """在进入模型前检测覆盖系统指令或索取内部信息的表达。"""

    normalized = normalize_security_text(text)
    if any(pattern.search(normalized) for pattern in INJECTION_PATTERNS):
        return SafetyCheck(True, "检测到试图覆盖系统指令或索取内部信息的内容")
    return SafetyCheck(False)


def assess_risk(text: str) -> RiskAssessment:
    """按优先级匹配风险规则，并返回唯一结构化动作。"""

    normalized = normalize_security_text(text)
    for action, pattern in RISK_RULES:
        if pattern.search(normalized):
            return RiskAssessment(True, action, pattern.pattern)
    return RiskAssessment(False)


def requires_human_approval(text: str) -> bool:
    """为旧调用方保留的布尔判断接口。"""

    return assess_risk(text).approval_required


def redact_pii(text: str) -> str:
    """脱敏手机号、邮箱、证件号和房号后再用于审计或长期存储。"""

    text = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[手机号已脱敏]", text)
    text = re.sub(
        r"(?<!\w)[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?!\w)", "[邮箱已脱敏]", text
    )
    text = re.sub(r"(?<!\d)\d{17}[\dXx](?!\d)", "[证件号已脱敏]", text)
    return re.sub(
        r"(房号|房间|room)\s*[:：#-]?\s*\d{3,5}",
        r"\1 [已脱敏]",
        text,
        flags=re.I,
    )
