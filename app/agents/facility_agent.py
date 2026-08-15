"""设施服务 Agent：基于酒店知识回答，并按需登记设施服务工单。"""

from __future__ import annotations

from app.agents import BaseAgent
from app.core.state_manager import AgentResult, ChatRequest, Intent, ResultStatus, Source
from app.rag.rag_prompt import RAG_SYSTEM_PROMPT
from app.skills import assert_tool_allowed

SERVICE_ACTION_WORDS = ("预约", "登记", "安排", "接送", "洗衣", "会议室")
TRANSFER_SERVICE_WORDS = ("接机", "送机", "接送机", "机场接送")


class FacilityAgent(BaseAgent):
    """早餐、接送、洗衣、停车、会议室和泳池的独立业务 Agent。"""

    intent = Intent.FACILITY
    name = "facility_agent"

    async def answer(self, request: ChatRequest, request_id: str) -> AgentResult:
        """检索设施规则；资料不足时拒绝猜测，有动作词时创建工单。"""

        # 检索器不经过 HotelTools，因此在调用点执行同一套 Skill 最小权限检查。
        assert_tool_allowed("knowledge.retrieve")
        documents = await self.dependencies.knowledge.retrieve(request.message)
        if not documents:
            return self.result(
                ResultStatus.REFUSED,
                "设施知识库没有足够依据，已停止自动回答，请联系前台确认。",
            )

        sources = [
            Source(
                id=str(item.metadata["id"]),
                title=str(item.metadata["title"]),
                section=str(item.metadata["section"]),
            )
            for item in documents
        ]
        work_order: dict[str, object] | None = None
        # “咨询”和“预约/安排”分开处理，避免仅提问就产生工单。
        if any(word in request.message for word in SERVICE_ACTION_WORDS):
            category = (
                "transfer"
                if any(word in request.message for word in TRANSFER_SERVICE_WORDS)
                else "facility"
            )
            work_order = await self.dependencies.tools.call(
                "create_work_order",
                {
                    "category": category,
                    "message": request.message,
                    **self.business_context(request),
                },
                request_id=request_id,
                session_id=request.session_id,
            )

        context = "\n\n".join(
            f"[{item.metadata['id']}] {item.page_content}" for item in documents
        )
        text = await self.dependencies.model.generate(
            RAG_SYSTEM_PROMPT
            + "\n你负责酒店设施服务。可以登记需求，但不得声称预约已经由真实业务系统确认。",
            (
                f"客人请求：{request.message}\n"
                f"用户记忆：{self.memory_context(request)}\n"
                f"设施知识：\n{context}\n"
                f"登记结果：{work_order or '本次仅咨询，没有创建工单'}"
            ),
        )
        data: dict[str, object] = {
            "retriever": self.dependencies.knowledge.backend,
            "service_scope": ["早餐", "接送", "洗衣", "停车", "会议室", "泳池"],
        }
        if work_order:
            data["work_order"] = work_order
        return self.result(
            ResultStatus.COMPLETED,
            text,
            data=data,
            sources=sources,
        )
