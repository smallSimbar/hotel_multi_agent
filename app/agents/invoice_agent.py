"""发票资料 Agent：仅生成资料预览，不执行开票、付款或红冲。"""

from app.agents import BaseAgent
from app.core.state_manager import AgentResult, ChatRequest, Intent, ResultStatus


class InvoiceAgent(BaseAgent):
    """整理发票请求并约束模型不得声称业务已经完成。"""

    intent = Intent.INVOICE
    name = "invoice_agent"

    async def answer(self, request: ChatRequest, request_id: str) -> AgentResult:
        """调用发票预览工具，再基于返回资料生成说明。"""

        data = await self.dependencies.tools.call(
            "preview_invoice",
            {"message": request.message, **self.business_context(request)},
        )
        text = await self.dependencies.model.generate(
            "你是发票资料助手。只能说明资料要求，不得声称已经开票或付款。",
            (
                f"客人：{request.message}\n"
                f"用户记忆：{self.memory_context(request)}\n"
                f"工具结果：{data}"
            ),
        )
        return self.result(ResultStatus.COMPLETED, text, data=data)
