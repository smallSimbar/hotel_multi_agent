"""Agent 节点注册表与并行执行边界。"""

from __future__ import annotations

import asyncio

from app.agents import BaseAgent
from app.core.agent_router import AgentTask
from app.core.state_manager import AgentResult, ChatRequest, Intent, ResultStatus
from app.skills import SkillRegistry, activate_skill, skill_registry


class NodeRegister:
    """按意图查找 Agent，并隔离单个 Agent 的异常。"""

    def __init__(
        self,
        agents: dict[Intent, BaseAgent],
        registry: SkillRegistry = skill_registry,
    ) -> None:
        self.agents = agents
        self.registry = registry

    async def run(
        self, tasks: list[AgentTask], request: ChatRequest, request_id: str
    ) -> list[AgentResult]:
        """把隔离后的子请求并发交给对应 Agent，局部失败只降级对应结果。"""

        async def guarded(task: AgentTask) -> AgentResult:
            agent = self.agents[task.intent]
            manifest = self.registry.resolve(task.intent)
            if manifest.agent != agent.name:
                raise RuntimeError(
                    f"Skill {manifest.skill_id} 注册的 Agent 与运行时不一致"
                )
            task_request = request.model_copy(update={"message": task.message})
            try:
                # ContextVar 对 asyncio 任务隔离生效，并发 Skill 不会串用工具白名单。
                with activate_skill(manifest):
                    result = await agent.answer(task_request, request_id)
            except Exception:
                result = agent.result(
                    ResultStatus.DEGRADED,
                    "当前服务暂时不可用，未执行实际业务操作，请联系前台。",
                )
            return result.model_copy(
                update={
                    "skill_id": manifest.skill_id,
                    "skill_version": manifest.version,
                }
            )

        return list(await asyncio.gather(*(guarded(task) for task in tasks)))
