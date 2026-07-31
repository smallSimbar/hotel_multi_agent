"""监测业务知识文件变化，并自动部署新的 Qdrant 索引版本。"""

from __future__ import annotations

import asyncio
import logging
import time

from app.core.state_manager import StateManager
from app.rag.vector_store import HotelKnowledgeBase, knowledge_version

logger = logging.getLogger("hotel_agent.knowledge_sync")


class KnowledgeIndexSynchronizer:
    """轮询语料版本，文件稳定后原子切换到对应的活动索引。"""

    def __init__(
        self,
        knowledge: HotelKnowledgeBase,
        state: StateManager,
        update_lock: asyncio.Lock,
        *,
        poll_seconds: float,
    ) -> None:
        self.knowledge = knowledge
        self.state = state
        self.update_lock = update_lock
        self.poll_seconds = poll_seconds
        self.retry_seconds = max(30.0, poll_seconds)

    async def sync_current(self) -> dict[str, str | None] | None:
        """比较磁盘与活动版本，仅在不一致时部署。"""

        async with self.update_lock:
            source_version = await asyncio.to_thread(
                knowledge_version, self.knowledge.docs_dir
            )
            status = await self.knowledge.status()
            if status.get("active_version") == source_version:
                return None
            deployment = await self.knowledge.deploy()
            self.state.audit(
                "knowledge-auto-sync",
                "knowledge_index_auto_synced",
                {
                    "operator": "system:knowledge-sync",
                    "source_version": source_version,
                    "index_version": deployment.get("version"),
                    "previous": deployment.get("previous"),
                },
            )
            logger.info(
                "knowledge_index_auto_synced",
                extra={
                    "source_version": source_version,
                    "index_version": deployment.get("version"),
                },
            )
            return deployment

    async def run(self) -> None:
        """持续观察版本；连续两次一致才部署，避免读取写入中的文件。"""

        observed_version: str | None = None
        stable_observations = 0
        synced_version: str | None = None
        retry_at = 0.0
        while True:
            try:
                current_version = await asyncio.to_thread(
                    knowledge_version, self.knowledge.docs_dir
                )
                if current_version != observed_version:
                    observed_version = current_version
                    stable_observations = 1
                    retry_at = 0.0
                else:
                    stable_observations += 1
                if (
                    stable_observations >= 2
                    and current_version != synced_version
                    and time.monotonic() >= retry_at
                ):
                    deployment = await self.sync_current()
                    synced_version = (
                        str(deployment.get("version"))
                        if deployment and deployment.get("version")
                        else current_version
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                retry_at = time.monotonic() + self.retry_seconds
                self.state.audit(
                    "knowledge-auto-sync",
                    "knowledge_index_auto_sync_failed",
                    {
                        "operator": "system:knowledge-sync",
                        "source_version": observed_version,
                        "error_type": type(exc).__name__,
                        "retry_seconds": self.retry_seconds,
                    },
                )
                logger.exception("knowledge_index_auto_sync_failed")
            await asyncio.sleep(self.poll_seconds)
