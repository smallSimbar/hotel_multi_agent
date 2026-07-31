"""投诉受理 Agent：登记工单并生成不包含赔付承诺的回复。"""

from app.agents import BaseAgent
from app.core.state_manager import AgentResult, ChatRequest, Intent, ResultStatus


class ComplaintAgent(BaseAgent):
    """处理普通投诉；涉及赔偿或退款时会在工作流安全节点提前拦截。"""

    intent = Intent.COMPLAINT
    name = "complaint_agent"

    async def answer(self, request: ChatRequest, request_id: str) -> AgentResult:
        """创建投诉工单，并让模型根据工单结果组织安抚话术。"""

        data = await self.dependencies.tools.call(
            "create_work_order",
            {
                "category": "complaint",
                "message": request.message,
                **self.business_context(request),
            },
            request_id=request_id,
            session_id=request.session_id,
        )
        text = await self.dependencies.model.generate(
            "你是投诉受理助手。表达歉意，确认已记录工单，不承诺退款或补偿。",
            (
                f"客人：{request.message}\n"
                f"历史记忆：{self.memory_context(request)}\n"
                f"工具结果：{data}"
            ),
        )
        return self.result(ResultStatus.COMPLETED, text, data=data)
