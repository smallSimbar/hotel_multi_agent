"""Redis 短期记忆：保存一次入住期间的上下文并自动过期。"""

from __future__ import annotations

import asyncio
import copy
import json
import time
from collections.abc import Awaitable
from typing import Any, Protocol, cast

from redis.asyncio import Redis


class ShortMemoryStore(Protocol):
    """短期会话存储需要提供的最小异步接口。"""

    backend: str

    async def load(self, session_id: str) -> dict[str, Any]: ...

    async def save(
        self,
        session_id: str,
        value: dict[str, Any],
        *,
        ttl_seconds: int | None = None,
    ) -> None: ...

    async def ping(self) -> bool: ...


class ShortMemory:
    """Redis 中保存一次入住期间的会话、房间信息和待办工单。"""

    backend = "redis"

    def __init__(self, redis_url: str, ttl_seconds: int) -> None:
        self.client: Redis = Redis.from_url(redis_url, decode_responses=True)
        self.ttl_seconds = ttl_seconds

    def _key(self, session_id: str) -> str:
        """添加固定命名空间，避免与 Redis 中其他业务键冲突。"""

        return f"hotel:session:{session_id}"

    async def load(self, session_id: str) -> dict[str, Any]:
        """读取会话 JSON；键不存在时返回空字典。"""

        value = await self.client.get(self._key(session_id))
        if not value:
            return {}
        decoded = json.loads(value)
        # Redis 内容可能被旧版本或运维操作破坏，非对象值不得进入模型上下文。
        return decoded if isinstance(decoded, dict) else {}

    async def save(
        self,
        session_id: str,
        value: dict[str, Any],
        *,
        ttl_seconds: int | None = None,
    ) -> None:
        """保存会话并按本次入住策略刷新 TTL。"""

        await self.client.set(
            self._key(session_id),
            json.dumps(value, ensure_ascii=False),
            ex=ttl_seconds or self.ttl_seconds,
        )

    async def ping(self) -> bool:
        """检查 Redis 客户端是否可用。"""

        operation = cast(Awaitable[bool], self.client.ping())
        return bool(await operation)


class InMemoryShortMemory:
    """供本地开发和测试使用的进程内会话记忆，重启进程后自动清空。"""

    backend = "memory"

    def __init__(self, ttl_seconds: int) -> None:
        self.ttl_seconds = ttl_seconds
        self._values: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = asyncio.Lock()

    async def load(self, session_id: str) -> dict[str, Any]:
        """读取未过期的会话，并返回副本避免调用方修改内部状态。"""

        async with self._lock:
            stored = self._values.get(session_id)
            if not stored:
                return {}
            expires_at, value = stored
            if expires_at <= time.monotonic():
                self._values.pop(session_id, None)
                return {}
            return copy.deepcopy(value)

    async def save(
        self,
        session_id: str,
        value: dict[str, Any],
        *,
        ttl_seconds: int | None = None,
    ) -> None:
        """保存会话副本，并按与 Redis 相同的 TTL 语义刷新过期时间。"""

        ttl = ttl_seconds or self.ttl_seconds
        async with self._lock:
            self._values[session_id] = (
                time.monotonic() + ttl,
                copy.deepcopy(value),
            )

    async def ping(self) -> bool:
        """进程存活时内存存储即可使用。"""

        return True
