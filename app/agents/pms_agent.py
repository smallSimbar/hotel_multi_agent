"""PMS 查询 Agent：从统一适配器读取房态，但不直接修改订单。"""

from app.agents import BaseAgent
from app.core.state_manager import AgentResult, ChatRequest, Intent, ResultStatus


class PmsAgent(BaseAgent):
    """把预订与房态问题转换为受控 PMS 查询。"""

    intent = Intent.PMS
    name = "pms_agent"

    async def answer(self, request: ChatRequest, request_id: str) -> AgentResult:
        """调用模拟或真实 PMS，并直接格式化精确房态数据。"""

        data = await self.dependencies.tools.call(
            "query_room_availability",
            {"message": request.message, **self.business_context(request)},
        )
        room_lines = [
            (
                f"{item['room_type_name']}可售 {item['available_rooms']} 间，"
                f"参考价 {item['standard_rate']} {item['currency']}"
            )
            for item in data.get("availability", [])
        ]
        availability_text = "；".join(room_lines) if room_lines else "没有匹配房型"
        text = (
            f"{data['arrival_date']} 至 {data['departure_date']}："
            f"{availability_text}。{data['message']}"
        )
        return self.result(ResultStatus.COMPLETED, text, data=data)
