"""带缓存的深度就绪检查，避免健康探针频繁消耗模型调用。"""

from __future__ import annotations

import asyncio
import time
from typing import TypedDict

from app.agents import KnowledgeRetriever
from app.core.agent_router import ModelGateway
from app.memory import MemoryManager


class ReadinessResult(TypedDict):
    ready: bool
    model: bool
    knowledge: bool
    short_memory: bool
    short_memory_backend: str
    redis: bool
    mysql: bool


class ReadinessChecker:
    """并行探测模型、向量库和记忆依赖，并缓存短时间结果。"""

    def __init__(
        self,
        model: ModelGateway,
        knowledge: KnowledgeRetriever,
        memory: MemoryManager,
        *,
        cache_seconds: int,
    ) -> None:
        self.model = model
        self.knowledge = knowledge
        self.memory = memory
        self.cache_seconds = cache_seconds
        self._cached: ReadinessResult | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def check(self) -> ReadinessResult:
        """返回缓存结果；过期后只允许一个协程执行真实探测。"""

        now = time.monotonic()
        if self._cached and now < self._expires_at:
            return self._cached
        async with self._lock:
            now = time.monotonic()
            if self._cached and now < self._expires_at:
                return self._cached
            model_ok, knowledge_ok, memory = await asyncio.gather(
                self.model.health(),
                self.knowledge.health(),
                self.memory.health(),
            )
            result: ReadinessResult = {
                "ready": (
                    model_ok
                    and knowledge_ok
                    and memory["short_memory"]
                    and memory["mysql"]
                ),
                "model": model_ok,
                "knowledge": knowledge_ok,
                "short_memory": memory["short_memory"],
                "short_memory_backend": self.memory.short_memory_backend,
                "redis": memory["redis"],
                "mysql": memory["mysql"],
            }
            self._cached = result
            self._expires_at = now + self.cache_seconds
            return result
