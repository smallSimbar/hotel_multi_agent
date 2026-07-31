"""客房服务 Agent：把毛巾、清洁等需求登记为服务工单。"""

from app.agents import BaseAgent
from app.core.state_manager import AgentResult, ChatRequest, Intent, ResultStatus


class RoomServiceAgent(BaseAgent):
    """处理低风险客房服务请求。"""

    intent = Intent.ROOM_SERVICE
    name = "room_service_agent"

    async def answer(self, request: ChatRequest, request_id: str) -> AgentResult:
        """创建客房工单，并生成不超出工具结果的回复。"""

        data = await self.dependencies.tools.call(
            "create_work_order",
            {
                "category": "room_service",
                "message": request.message,
                **self.business_context(request),
            },
            request_id=request_id,
            session_id=request.session_id,
        )
        text = await self.dependencies.model.generate(
            "你是客房服务助手。准确复述内部模拟工单结果，不作额外承诺。",
            (
                f"客人：{request.message}\n"
                f"用户记忆：{self.memory_context(request)}\n"
                f"工具结果：{data}"
            ),
        )
        return self.result(ResultStatus.COMPLETED, text, data=data)
