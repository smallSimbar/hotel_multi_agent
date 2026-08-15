"""测试替身与 FastAPI 客户端夹具，保证测试不依赖真实模型和基础设施。"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.messages import BaseMessage
from langchain_core.tools import tool

from app.api.main import create_app
from app.core.agent_router import AgentTask
from app.core.config import settings
from app.core.state_manager import Intent


class FakeQwenGateway:
    configured = True
    model_name = "fake-qwen"

    def __init__(self) -> None:
        self.classify_calls = 0

    def _intents_for(self, message: str) -> list[Intent]:
        intents: list[Intent] = []
        if any(word in message for word in ("毛巾", "清洁")) or re.search(
            r"(送|补充).{0,8}(水|拖鞋|洗漱用品)",
            message,
        ):
            intents.append(Intent.ROOM_SERVICE)
        if any(
            word in message
            for word in (
                "早餐",
                "泳池",
                "健身房",
                "设施",
                "接送",
                "接机",
                "送机",
                "洗衣",
                "会议室",
                "停车",
            )
        ):
            intents.append(Intent.FACILITY)
        if any(word in message for word in ("投诉", "太吵", "噪音")):
            intents.append(Intent.COMPLAINT)
        if "发票" in message:
            intents.append(Intent.INVOICE)
        if any(word in message for word in ("预订", "房态", "空房")):
            intents.append(Intent.PMS)
        return intents or [Intent.FAQ]

    async def plan(self, message: str) -> list[AgentTask]:
        self.classify_calls += 1
        segments = [
            item.strip()
            for item in re.split(
                r"\s*[,，]?\s*(?:同时|另外|还有|并且|以及|顺便)\s*",
                message,
            )
            if item.strip()
        ]
        tasks: dict[Intent, AgentTask] = {}
        for segment in segments or [message]:
            for intent in self._intents_for(segment):
                existing = tasks.get(intent)
                if existing is None:
                    tasks[intent] = AgentTask(intent=intent, message=segment)
                elif segment not in existing.message:
                    tasks[intent] = existing.model_copy(
                        update={"message": f"{existing.message}；{segment}"}
                    )
        return list(tasks.values())

    async def classify(self, message: str) -> list[Intent]:
        return [task.intent for task in await self.plan(message)]

    async def contextualize(
        self, message: str, history: Sequence[BaseMessage]
    ) -> str:
        if message == "长沙" and any("天气" in str(item.content) for item in history):
            return "长沙现在天气怎么样"
        if message == "取消它" and any("订单" in str(item.content) for item in history):
            return "取消订单并退款"
        return message

    async def generate(self, system_prompt: str, user_prompt: str) -> str:
        del system_prompt
        return f"千问测试回答：{user_prompt[:80]}"

    async def health(self) -> bool:
        return True


class FakeKnowledgeBase:
    backend = "langchain_qdrant"

    def __init__(self) -> None:
        self.deploy_calls = 0
        self.active_version: str | None = None

    async def retrieve(self, query: str) -> list[Document]:
        if "火星" in query:
            return []
        if "早餐" in query:
            return [
                Document(
                    page_content="早餐供应时间为 07:00–10:00，地点为 2 楼。",
                    metadata={
                        "id": "hotel_rule-3",
                        "title": "成功酒店业务运营手册（测试数据）",
                        "section": "早餐",
                    },
                )
            ]
        return [
            Document(
                page_content="标准入住时间为 14:00 后，退房时间为次日 12:00 前。",
                metadata={
                    "id": "hotel_rule-1",
                    "title": "成功酒店业务运营手册（测试数据）",
                    "section": "入住与退房",
                },
            )
        ]

    async def health(self) -> bool:
        return True

    async def deploy(self) -> dict[str, str | None]:
        self.deploy_calls += 1
        self.active_version = f"test-version-{self.deploy_calls}"
        return {
            "active_collection": f"hotel_docs_{self.active_version}",
            "version": self.active_version,
            "previous": None,
        }

    async def status(self) -> dict[str, object]:
        return {
            "active_collection": (
                f"hotel_docs_{self.active_version}" if self.active_version else None
            ),
            "active_version": self.active_version,
            "versions": (
                [f"hotel_docs_{self.active_version}"]
                if self.active_version
                else []
            ),
        }


class FakeMemoryManager:
    short_memory_backend = "redis"

    def __init__(self) -> None:
        self.history: dict[str, list[dict[str, str]]] = {}

    async def enrich(self, request):
        history = self.history.get(request.session_id, [])
        if history:
            memory_context = json.dumps(
                {"current_stay": {"history": history}, "guest_profile": {}},
                ensure_ascii=False,
            )
            return request.model_copy(
                update={
                    "context": request.context | {"memory_context": memory_context}
                }
            )
        return request

    async def remember(self, request, response):
        self.history.setdefault(request.session_id, []).append(
            {
                "request": request.message,
                "response": "；".join(item.message for item in response.results),
                "results": [
                    {
                        "agent": item.agent,
                        "intent": item.intent.value,
                        "status": item.status.value,
                        "message": item.message,
                    }
                    for item in response.results
                ],
            }
        )

    async def get_history(self, session_id):
        return self.history.get(session_id, [])

    async def health(self):
        return {"short_memory": True, "redis": True, "mysql": True}


@tool
async def fake_web_search(query: str) -> str:
    """返回固定的测试网页搜索结果。"""
    del query
    return (
        '{"answer":"长沙可考虑岳麓山、橘子洲和湖南博物院，出行前请核实开放信息。",'
        '"sources":[{"title":"changsha.gov.cn","url":"https://www.changsha.gov.cn/"}]}'
    )


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    with TestClient(
        create_app(
            tmp_path / "test.db",
            model=FakeQwenGateway(),
            knowledge=FakeKnowledgeBase(),
            memory=FakeMemoryManager(),
            web_search=fake_web_search,
            current_settings=replace(
                settings,
                admin_token="dev-admin-change-me",
                # 测试使用固定指标令牌，避免本机 .env.local 改变接口预期。
                metrics_token="test-metrics-token",
            ),
        )
    ) as test_client:
        knowledge_docs = tmp_path / "knowledge"
        knowledge_docs.mkdir()
        test_client.app.state.knowledge_docs_dir = knowledge_docs
        # 所有常规 API 用例先经过模拟 PMS 核验，并使用浏览器一致的 HttpOnly Cookie。
        session = test_client.post(
            "/api/v1/guest/session",
            json={
                "guest_id": "GUEST-001",
                "room_number": "1208",
                "memory_consent": True,
            },
        )
        assert session.status_code == 200
        yield test_client


@pytest.fixture
def admin_headers() -> dict[str, str]:
    return {"X-Admin-Token": "dev-admin-change-me"}
