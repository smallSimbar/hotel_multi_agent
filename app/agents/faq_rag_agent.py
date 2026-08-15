"""通用问答 Agent：按优先级选择系统时钟、联网搜索或酒店知识库。"""

import json

from app.agents import BaseAgent
from app.core.state_manager import AgentResult, ChatRequest, Intent, ResultStatus, Source
from app.rag.rag_prompt import RAG_SYSTEM_PROMPT
from app.skills import assert_tool_allowed
from app.tools.time_api import is_current_time_query
from app.tools.web_search import WebSearchResult, is_web_search_query


class FaqRagAgent(BaseAgent):
    """处理无法归入专项业务的时间、周边和酒店政策问题。"""

    intent = Intent.FAQ
    name = "faq_rag_agent"

    async def answer(self, request: ChatRequest, request_id: str) -> AgentResult:
        """先匹配实时工具，再回退到有来源约束的 RAG 检索。"""

        # 时间问题不能交给模型记忆或知识库回答，必须以系统时钟为准。
        if is_current_time_query(request.message):
            clock = await self.dependencies.tools.call(
                "get_current_time",
                {
                    "timezone": request.context.get(
                        "timezone", self.dependencies.timezone
                    )
                },
            )
            text = (
                f"{clock['date']} {clock['time']}，{clock['weekday']}，"
                f"时区 {clock['timezone']}。"
            )
            return self.result(
                ResultStatus.COMPLETED,
                text,
                data={"tool": "get_current_time", **clock},
            )
        # 周边、天气等时效信息只允许来自显式联网搜索工具。
        if is_web_search_query(request.message):
            if self.dependencies.web_search is None:
                return self.result(
                    ResultStatus.DEGRADED,
                    "联网搜索工具尚未配置，请联系礼宾部获取周边信息。",
                )
            # 联网工具绕过 HotelTools 包装层，仍必须服从当前 Skill 白名单。
            assert_tool_allowed("qwen_web_search")
            raw_result = await self.dependencies.web_search.ainvoke(
                {"query": request.message}
            )
            search_result = WebSearchResult.model_validate(
                json.loads(str(raw_result))
            )
            sources = [
                Source(
                    id=f"web-{index}",
                    title=item.title,
                    section="网页搜索",
                    url=item.url,
                )
                for index, item in enumerate(search_result.sources, start=1)
            ]
            return self.result(
                ResultStatus.COMPLETED,
                search_result.answer,
                data={
                    "tool": "qwen_web_search",
                    "search_source_count": len(sources),
                },
                sources=sources,
            )
        # 其余 FAQ 使用酒店内部知识库，无召回内容时明确拒答。
        assert_tool_allowed("knowledge.retrieve")
        documents = await self.dependencies.knowledge.retrieve(request.message)
        if not documents:
            return self.result(
                ResultStatus.REFUSED,
                "知识库中没有足够依据，请联系前台确认。",
            )
        context = "\n\n".join(
            f"[{item.metadata['id']}] {item.page_content}" for item in documents
        )
        text = await self.dependencies.model.generate(
            RAG_SYSTEM_PROMPT,
            (
                f"问题：{request.message}\n"
                f"用户记忆：{self.memory_context(request)}\n\n"
                f"检索内容：\n{context}"
            ),
        )
        sources = [
            Source(
                id=str(item.metadata["id"]),
                title=str(item.metadata["title"]),
                section=str(item.metadata["section"]),
            )
            for item in documents
        ]
        return self.result(
            ResultStatus.COMPLETED,
            text,
            data={"retriever": self.dependencies.knowledge.backend},
            sources=sources,
        )
