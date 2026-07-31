"""验证短期会话、长期画像和用户授权规则。"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

from app.core.state_manager import AgentResult, ChatRequest, ChatResponse, Intent, ResultStatus
from app.memory.memory_manager import MemoryManager
from app.memory.short_memory import InMemoryShortMemory


class FakeShortMemory:
    def __init__(self) -> None:
        self.data: dict[str, dict[str, Any]] = {}

    async def load(self, session_id: str) -> dict[str, Any]:
        return self.data.get(session_id, {})

    async def save(
        self,
        session_id: str,
        value: dict[str, Any],
        *,
        ttl_seconds: int | None = None,
    ) -> None:
        if ttl_seconds:
            value = value | {"test_ttl_seconds": ttl_seconds}
        self.data[session_id] = value

    async def ping(self) -> bool:
        return True


class FakeLongMemory:
    def __init__(self) -> None:
        self.data: dict[str, dict[str, Any]] = {}

    async def load(self, guest_id: str) -> dict[str, Any]:
        return self.data.get(guest_id, {})

    async def save(
        self,
        guest_id: str,
        *,
        preferences: list[str],
        complaints: list[dict[str, str]],
        consumption_habits: dict[str, int],
    ) -> None:
        self.data[guest_id] = {
            "preferences": preferences,
            "complaints": complaints,
            "consumption_habits": consumption_habits,
        }

    async def ping(self) -> bool:
        return True

    async def delete(self, guest_id: str) -> bool:
        return self.data.pop(guest_id, None) is not None


def test_in_memory_short_memory_copies_values_and_expires() -> None:
    memory = InMemoryShortMemory(ttl_seconds=60)
    value = {"history": [{"request": "早餐几点"}]}

    asyncio.run(memory.save("session-1", value))
    value["history"][0]["request"] = "已被调用方修改"
    loaded = asyncio.run(memory.load("session-1"))
    asyncio.run(memory.save("expired", {"value": True}, ttl_seconds=-1))

    assert loaded["history"][0]["request"] == "早餐几点"
    assert asyncio.run(memory.load("expired")) == {}


def test_memory_saves_stay_context_and_guest_profile() -> None:
    short = FakeShortMemory()
    long = FakeLongMemory()
    memory = MemoryManager(short, long)  # type: ignore[arg-type]
    request = ChatRequest(
        session_id="stay-1",
        message="我喜欢高楼层无烟房，这次房间太吵了",
        idempotency_key="memory-test-0001",
        context={
            "guest_id": "guest-1",
            "room": "1208",
            "memory_consent": "granted",
        },
    )
    response = ChatResponse(
        request_id="request-1",
        session_id="stay-1",
        status=ResultStatus.COMPLETED,
        results=[
            AgentResult(
                intent=Intent.COMPLAINT,
                agent="complaint_agent",
                status=ResultStatus.COMPLETED,
                message="已记录",
                data={"work_order_id": "DEMO-1"},
            )
        ],
    )

    asyncio.run(memory.remember(request, response))
    enriched = asyncio.run(memory.enrich(request))
    history = asyncio.run(memory.get_history("stay-1"))

    assert short.data["stay-1"]["room"] == "1208"
    assert short.data["stay-1"]["pending_work_orders"] == ["DEMO-1"]
    assert history[0]["results"][0]["agent"] == "complaint_agent"
    assert long.data["guest-1"]["preferences"] == ["无烟房", "高楼层"]
    assert len(long.data["guest-1"]["complaints"]) == 1
    assert long.data["guest-1"]["consumption_habits"]["complaint"] == 1
    assert "guest_profile" in enriched.context["memory_context"]


def test_memory_does_not_create_guest_profile_without_consent() -> None:
    short = FakeShortMemory()
    long = FakeLongMemory()
    memory = MemoryManager(short, long)  # type: ignore[arg-type]
    request = ChatRequest(
        session_id="stay-2",
        message="我喜欢安静房间",
        idempotency_key="memory-test-0002",
        context={"guest_id": "guest-2"},
    )
    response = ChatResponse(
        request_id="request-2",
        session_id="stay-2",
        status=ResultStatus.COMPLETED,
        results=[],
    )

    asyncio.run(memory.remember(request, response))

    assert "guest-2" not in long.data


def test_stay_memory_expires_after_checkout_plus_seven_days() -> None:
    short = FakeShortMemory()
    memory = MemoryManager(
        short,  # type: ignore[arg-type]
        FakeLongMemory(),  # type: ignore[arg-type]
        post_stay_days=7,
        conversation_retention_days=30,
    )
    checkout = date.today() + timedelta(days=3)
    request = ChatRequest(
        session_id="stay-ttl",
        message="请记录本次入住偏好",
        idempotency_key="memory-test-0003",
        context={"check_out_date": checkout.isoformat()},
    )
    response = ChatResponse(
        request_id="request-3",
        session_id="stay-ttl",
        status=ResultStatus.COMPLETED,
        results=[],
    )

    asyncio.run(memory.remember(request, response))

    ttl = short.data["stay-ttl"]["test_ttl_seconds"]
    assert 9 * 86400 <= ttl <= 11 * 86400


def test_manager_retention_caps_long_future_stay() -> None:
    short = FakeShortMemory()
    memory = MemoryManager(
        short,  # type: ignore[arg-type]
        FakeLongMemory(),  # type: ignore[arg-type]
        post_stay_days=7,
        conversation_retention_days=30,
        retention_days_loader=lambda: 30,
    )
    checkout = date.today() + timedelta(days=60)
    request = ChatRequest(
        session_id="stay-cap",
        message="测试保留上限",
        idempotency_key="memory-test-0004",
        context={"check_out_date": checkout.isoformat()},
    )
    response = ChatResponse(
        request_id="request-4",
        session_id="stay-cap",
        status=ResultStatus.COMPLETED,
        results=[],
    )

    asyncio.run(memory.remember(request, response))

    assert short.data["stay-cap"]["test_ttl_seconds"] == 30 * 86400
