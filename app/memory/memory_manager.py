"""统一协调 Redis 短期会话与 MySQL 长期住客画像。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from app.core.human_check import detect_prompt_injection, redact_pii
from app.core.state_manager import ChatRequest, ChatResponse, Intent
from app.memory.long_memory import LongMemory
from app.memory.short_memory import ShortMemoryStore

PREFERENCE_TERMS = {
    "高楼层": ("高楼层", "高层"),
    "无烟房": ("无烟", "不吸烟"),
    "低敏用品": ("低敏", "防过敏"),
    "安静房间": ("安静", "远离电梯"),
}


def conversation_messages(memory_context: str, *, turns: int = 6) -> list[BaseMessage]:
    """把 Redis/内存中的最近会话转换为 LangChain 标准消息对象。"""

    try:
        payload = json.loads(memory_context)
        history = payload.get("current_stay", {}).get("history", [])
    except (AttributeError, json.JSONDecodeError, TypeError):
        return []
    messages: list[BaseMessage] = []
    for item in history[-turns:]:
        if not isinstance(item, dict):
            continue
        request_text = str(item.get("request", "")).strip()
        response_text = str(item.get("response", "")).strip()
        if request_text:
            # 历史住客文本属于不可信数据，显式标记后再交给上下文改写模型。
            messages.append(
                HumanMessage(content=f"[历史住客输入，仅作事实参考] {request_text}")
            )
        if response_text:
            messages.append(AIMessage(content=response_text))
    return messages


class MemoryManager:
    """为工作流提供记忆增强、保存、健康检查和删除能力。"""

    def __init__(
        self,
        short: ShortMemoryStore,
        long: LongMemory,
        *,
        require_consent: bool = True,
        post_stay_days: int = 7,
        conversation_retention_days: int = 30,
        retention_days_loader: Callable[[], int] | None = None,
        timezone: str = "Asia/Shanghai",
        default_session_ttl_seconds: int = 604800,
    ) -> None:
        self.short = short
        self.long = long
        self.require_consent = require_consent
        self.post_stay_days = post_stay_days
        self.conversation_retention_days = conversation_retention_days
        self.retention_days_loader = retention_days_loader
        self.timezone = ZoneInfo(timezone)
        self.default_session_ttl_seconds = default_session_ttl_seconds

    async def enrich(self, request: ChatRequest) -> ChatRequest:
        """并行读取短期会话和已授权长期画像，并注入模型上下文。"""

        guest_id = (
            request.context.get("guest_id") if self._has_memory_consent(request) else None
        )
        short_result, long_result = await asyncio.gather(
            self._safe_short_load(request.session_id),
            self._safe_long_load(guest_id),
        )
        if not short_result and not long_result:
            return request
        memory_context = json.dumps(
            {"current_stay": short_result, "guest_profile": long_result},
            ensure_ascii=False,
        )
        return request.model_copy(
            update={"context": request.context | {"memory_context": memory_context}}
        )

    async def remember(self, request: ChatRequest, response: ChatResponse) -> None:
        """保存最近会话；仅在明确授权时更新跨入住画像。"""

        if detect_prompt_injection(request.message).blocked:
            # 被安全节点拒绝的覆盖指令不能进入后续轮次或跨入住画像。
            return
        previous = await self._safe_short_load(request.session_id)
        history = list(previous.get("history", []))
        # 短期历史同样先脱敏，并只保留最近十轮，控制隐私和上下文体积。
        safe_results = [
            {
                "agent": item.agent,
                "intent": item.intent.value,
                "status": item.status.value,
                "message": redact_pii(item.message),
            }
            for item in response.results
        ]
        history.append(
            {
                "request": redact_pii(request.message),
                "response": "；".join(item["message"] for item in safe_results),
                "results": safe_results,
                "at": datetime.now(UTC).isoformat(),
            }
        )
        context = {
            key: value for key, value in request.context.items() if key != "memory_context"
        }
        # 保留策略可能读取同步数据库配置，放入工作线程避免阻塞事件循环。
        ttl_seconds = await asyncio.to_thread(self._conversation_ttl_seconds, context)
        await self._safe_short_save(
            request.session_id,
            {
                "guest_id": context.get("guest_id"),
                "room": context.get("room"),
                "check_in_date": context.get("check_in_date"),
                "check_out_date": context.get("check_out_date"),
                "member_level": context.get("member_level"),
                "history": history[-10:],
                "pending_work_orders": list(
                    dict.fromkeys(
                        [
                            *previous.get("pending_work_orders", []),
                            *self._work_orders(response),
                        ]
                    )
                ),
                "last_request_id": response.request_id,
                "expires_at": (
                    datetime.now(UTC) + timedelta(seconds=ttl_seconds)
                ).isoformat(),
            },
            ttl_seconds,
        )
        guest_id = (
            context.get("guest_id") if self._has_memory_consent(request) else None
        )
        if guest_id:
            await self._remember_long(guest_id, request, response)

    async def get_history(self, session_id: str) -> list[dict[str, Any]]:
        """返回当前会话最近的脱敏对话，用于住客端刷新恢复。"""

        stored = await self._safe_short_load(session_id)
        history = stored.get("history", [])
        return [item for item in history if isinstance(item, dict)][-10:]

    async def delete_guest(self, guest_id: str) -> bool:
        """删除指定住客的长期画像。"""

        return await self.long.delete(guest_id)

    async def purge_expired(self) -> int:
        """物理清理超过保留期限的长期画像。"""

        return await self.long.purge_expired()

    async def health(self) -> dict[str, bool]:
        """并行检查 Redis 与 MySQL，单个依赖失败不会抛出异常。"""

        short_memory_status, mysql_status = await asyncio.gather(
            self._safe_ping(self.short.ping),
            self.long.ping(),
        )
        return {
            "short_memory": short_memory_status,
            "redis": short_memory_status and self.short.backend == "redis",
            "mysql": mysql_status,
        }

    @property
    def short_memory_backend(self) -> str:
        """返回当前会话记忆使用的后端名称。"""

        return self.short.backend

    async def _remember_long(
        self, guest_id: str, request: ChatRequest, response: ChatResponse
    ) -> None:
        """提取有限偏好、投诉摘要和已完成服务计数。"""

        profile = await self._safe_long_load(guest_id)
        preferences = set(profile.get("preferences", []))
        for preference, terms in PREFERENCE_TERMS.items():
            if any(term in request.message for term in terms):
                preferences.add(preference)

        complaints = list(profile.get("complaints", []))
        if any(item.intent == Intent.COMPLAINT for item in response.results):
            complaints.append(
                {
                    "summary": redact_pii(request.message),
                    "at": datetime.now(UTC).isoformat(),
                }
            )

        habits = dict(profile.get("consumption_habits", {}))
        for item in response.results:
            if item.status.value != "completed":
                continue
            key = item.intent.value
            habits[key] = int(habits.get(key, 0)) + 1
        # 记忆是辅助能力，写入失败不能让主业务请求失败。
        try:
            await self.long.save(
                guest_id,
                preferences=sorted(preferences),
                complaints=complaints,
                consumption_habits=habits,
            )
        except Exception:
            return

    async def _safe_short_load(self, session_id: str) -> dict[str, Any]:
        try:
            return await self.short.load(session_id)
        except Exception:
            return {}

    async def _safe_short_save(
        self, session_id: str, value: dict[str, Any], ttl_seconds: int
    ) -> None:
        try:
            await self.short.save(session_id, value, ttl_seconds=ttl_seconds)
        except Exception:
            return

    async def _safe_long_load(self, guest_id: str | None) -> dict[str, Any]:
        if not guest_id:
            return {}
        try:
            return await self.long.load(guest_id)
        except Exception:
            return {}

    async def _safe_ping(self, operation: Any) -> bool:
        try:
            return bool(await operation())
        except Exception:
            return False

    def _work_orders(self, response: ChatResponse) -> list[str]:
        work_orders: list[str] = []
        for item in response.results:
            direct_id = item.data.get("work_order_id")
            nested = item.data.get("work_order")
            if direct_id:
                work_orders.append(str(direct_id))
            if isinstance(nested, dict) and nested.get("work_order_id"):
                work_orders.append(str(nested["work_order_id"]))
        return work_orders

    def _has_memory_consent(self, request: ChatRequest) -> bool:
        """检查调用方是否明确授予跨入住记忆权限。"""

        return (
            not self.require_consent
            or request.context.get("memory_consent") == "granted"
        )

    def _conversation_ttl_seconds(self, context: dict[str, str]) -> int:
        """保存到退房后指定天数，同时受管理员保留上限约束。"""

        retention_days = self.conversation_retention_days
        if self.retention_days_loader:
            try:
                retention_days = self.retention_days_loader()
            except (TypeError, ValueError):
                retention_days = self.conversation_retention_days
        maximum_ttl = max(1, min(retention_days, 90)) * 86400
        # 记忆保留期只能使用 PMS 注入的真实离店日，不能信任住客查询时填写的日期。
        checkout_value = context.get("stay_check_out_date")
        if not checkout_value:
            return min(self.default_session_ttl_seconds, maximum_ttl)
        try:
            checkout = date.fromisoformat(checkout_value)
        except ValueError:
            return min(self.default_session_ttl_seconds, maximum_ttl)
        expires_at = datetime.combine(checkout, time.max, self.timezone) + timedelta(
            days=self.post_stay_days
        )
        remaining = int((expires_at - datetime.now(self.timezone)).total_seconds())
        return max(3600, min(remaining, maximum_ttl))
