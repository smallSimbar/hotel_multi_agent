"""独立执行 Worker：持续处理数据库中的审批后动作任务。"""

from __future__ import annotations

import asyncio
import logging

from app.core.config import settings
from app.core.observability import MetricsRegistry, configure_logging
from app.core.state_manager import StateManager
from app.execution.executor import ActionExecutor
from app.execution.factory import build_action_adapter


class ExecutionWorker:
    """轮询持久化队列，并回收因进程退出而失去租约的任务。"""

    def __init__(
        self,
        state: StateManager,
        executor: ActionExecutor,
        *,
        lease_seconds: int,
        batch_size: int,
    ) -> None:
        self.state = state
        self.executor = executor
        self.lease_seconds = lease_seconds
        self.batch_size = batch_size
        self.logger = logging.getLogger("hotel_agent.worker")

    async def run_once(self) -> int:
        """执行一批任务并返回扫描到的任务数量。"""

        # 队列仓库是同步数据库实现，统一移出事件循环线程。
        recovered = await asyncio.to_thread(
            self.state.recover_stale_executions, self.lease_seconds
        )
        execution_ids = await asyncio.to_thread(
            self.state.queued_execution_ids, self.batch_size
        )
        for execution_id in execution_ids:
            await self.executor.run_job(execution_id)
        if execution_ids or recovered:
            self.logger.info(
                "execution_batch_completed",
                extra={"queued": len(execution_ids), "recovered": recovered},
            )
        return len(execution_ids)

    async def run_forever(self, poll_interval_seconds: float) -> None:
        """持续轮询；空队列时等待，避免无意义占用数据库。"""

        while True:
            try:
                await self.run_once()
            except Exception:
                self.logger.exception("execution_worker_iteration_failed")
            await asyncio.sleep(poll_interval_seconds)


async def run_worker() -> None:
    """装配独立 Worker 使用的状态库、适配器和执行器。"""

    configure_logging(settings.log_level)
    # Worker 不拥有改表权限，部署或本地启动前必须先执行独立迁移。
    state = StateManager(settings.state_database, auto_migrate=False)
    metrics = MetricsRegistry()
    executor = ActionExecutor(
        state,
        build_action_adapter(settings),
        metrics=metrics,
    )
    worker = ExecutionWorker(
        state,
        executor,
        lease_seconds=settings.execution_lease_seconds,
        batch_size=settings.execution_batch_size,
    )
    await worker.run_forever(settings.execution_poll_interval_seconds)


def main() -> None:
    """命令行入口，允许 Ctrl+C 正常停止 Worker。"""

    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
