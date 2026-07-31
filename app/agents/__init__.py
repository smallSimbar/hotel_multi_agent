"""Agent 公共契约、依赖集合与标准结果构造器。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from langchain_core.documents import Document
from langchain_core.tools import BaseTool

from app.core.agent_router import ModelGateway
from app.core.state_manager import AgentResult, ChatRequest, Intent, ResultStatus, Source
from app.tools import HotelTools


class KnowledgeRetriever(Protocol):
    """Agent 所需的最小知识检索能力。"""

    backend: str

    async def retrieve(self, query: str) -> list[Document]: ...

    async def health(self) -> bool: ...


@dataclass
class AgentDependencies:
    """所有专项 Agent 共享的外部依赖。"""

    model: ModelGateway
    tools: HotelTools
    knowledge: KnowledgeRetriever
    timezone: str = "Asia/Shanghai"
    web_search: BaseTool | None = None


class BaseAgent:
    """专项 Agent 基类，统一上下文过滤和返回结构。"""

    intent: Intent
    name: str

    def __init__(self, dependencies: AgentDependencies) -> None:
        self.dependencies = dependencies

    async def answer(self, request: ChatRequest, request_id: str) -> AgentResult:
        raise NotImplementedError

    def business_context(self, request: ChatRequest) -> dict[str, str]:
        """移除仅供模型参考的记忆字段，避免它被发送给业务工具。"""

        return {
            key: value
            for key, value in request.context.items()
            if key != "memory_context"
        }

    def memory_context(self, request: ChatRequest) -> str:
        """返回可供模型参考的已授权记忆文本。"""

        return request.context.get("memory_context", "无可用历史记忆")

    def result(
        self,
        status: ResultStatus,
        message: str,
        *,
        data: dict[str, object] | None = None,
        sources: list[Source] | None = None,
        approval_id: str | None = None,
    ) -> AgentResult:
        """构造包含意图、Agent 名称、来源和审批信息的标准结果。"""

        return AgentResult(
            intent=self.intent,
            agent=self.name,
            status=status,
            message=message,
            data=data or {},
            sources=sources or [],
            approval_id=approval_id,
        )
