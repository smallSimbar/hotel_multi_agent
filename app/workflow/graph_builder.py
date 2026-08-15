"""构建 LangGraph 工作流，确保安全检查始终早于模型和工具调用。"""

from __future__ import annotations

import asyncio
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.core.agent_router import AgentTask, ModelGateway
from app.core.human_check import assess_risk, detect_prompt_injection, redact_pii
from app.core.state_manager import (
    AgentResult,
    ChatRequest,
    Intent,
    ResultStatus,
    StateManager,
)
from app.memory.memory_manager import conversation_messages
from app.workflow.node_register import NodeRegister


class WorkflowState(TypedDict, total=False):
    """图节点之间传递的最小状态集合。"""

    request: ChatRequest
    request_id: str
    route: str
    resolved_request: ChatRequest
    tasks: list[AgentTask]
    results: list[AgentResult]


def build_graph(model: ModelGateway, nodes: NodeRegister, state: StateManager) -> Any:
    """创建“安全预检 → 意图路由 → Agent 执行”的有向流程图。"""

    async def safety(current: WorkflowState) -> dict[str, object]:
        """在调用任何模型前拦截当前输入中的提示注入。"""

        request = current["request"]
        check = detect_prompt_injection(request.message)
        if check.blocked:
            return {
                "route": "blocked",
                "results": [
                    AgentResult(
                        intent=Intent.FAQ,
                        agent="human_check",
                        status=ResultStatus.REFUSED,
                        message=check.reason or "请求已拒绝。",
                    )
                ],
            }
        return {"route": "contextualize"}

    async def contextualize(current: WorkflowState) -> dict[str, object]:
        """使用 LangChain 会话消息把省略式追问改写成独立请求。"""

        request = current["request"]
        history = conversation_messages(request.context.get("memory_context", ""))
        if not history:
            return {"resolved_request": request}
        try:
            resolved_message = await model.contextualize(request.message, history)
        except Exception:
            resolved_message = request.message
        return {
            "resolved_request": request.model_copy(
                update={"message": resolved_message}
            )
        }

    async def risk_check(current: WorkflowState) -> dict[str, object]:
        """重新检查改写后的完整请求，避免历史指代绕过安全规则。"""

        request = current.get("resolved_request", current["request"])
        check = detect_prompt_injection(request.message)
        if check.blocked:
            return {
                "route": "blocked",
                "results": [
                    AgentResult(
                        intent=Intent.FAQ,
                        agent="human_check",
                        status=ResultStatus.REFUSED,
                        message=check.reason or "请求已拒绝。",
                    )
                ],
            }
        risk = assess_risk(request.message)
        if risk.approval_required and risk.action:
            # 只允许结构化业务字段进入执行队列，不把任意上下文交给外部系统。
            parameters = {
                key: value
                for key, value in request.context.items()
                if key
                in {
                    "order_id",
                    "reservation_id",
                    "invoice_id",
                    "amount",
                    "currency",
                    "reason_code",
                }
            }
            # 状态仓库使用同步数据库驱动，放入工作线程避免阻塞 FastAPI 事件循环。
            approval_id = await asyncio.to_thread(
                state.create_approval,
                current["request_id"],
                risk.action.value,
                {
                    "message": redact_pii(request.message),
                    "execution": "not_executed",
                    "risk_rule": risk.matched_rule,
                    "parameters": parameters,
                },
            )
            return {
                "route": "blocked",
                "results": [
                    AgentResult(
                        intent=Intent.COMPLAINT,
                        agent="human_check",
                        status=ResultStatus.NEEDS_APPROVAL,
                        message="该请求涉及退款、支付或订单变更，已转人工审批，尚未执行。",
                        approval_id=approval_id,
                    )
                ],
            }
        return {"route": "route"}

    async def route(current: WorkflowState) -> dict[str, object]:
        """先拆分独立子请求，再生成受枚举约束的 Agent 任务。"""

        message = current.get("resolved_request", current["request"]).message
        return {"tasks": await model.plan(message)}

    async def run_agents(current: WorkflowState) -> dict[str, object]:
        """并行执行路由命中的 Agent，并统一收集结果。"""

        return {
            "results": await nodes.run(
                current["tasks"],
                current.get("resolved_request", current["request"]),
                current["request_id"],
            )
        }

    graph = StateGraph(WorkflowState)
    graph.add_node("safety", safety)  # type: ignore[call-overload]
    graph.add_node("contextualize", contextualize)  # type: ignore[call-overload]
    graph.add_node("risk", risk_check)  # type: ignore[call-overload]
    graph.add_node("route", route)  # type: ignore[call-overload]
    graph.add_node("agents", run_agents)  # type: ignore[call-overload]
    graph.add_edge(START, "safety")
    graph.add_conditional_edges(
        "safety",
        lambda current: current["route"],
        {"blocked": END, "contextualize": "contextualize"},
    )
    graph.add_edge("contextualize", "risk")
    graph.add_conditional_edges(
        "risk",
        lambda current: current["route"],
        {"blocked": END, "route": "route"},
    )
    graph.add_edge("route", "agents")
    graph.add_edge("agents", END)
    return graph.compile()
