"""千问联网搜索工具：用于旅游、天气和周边等时效性问题。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from langchain_core.tools import BaseTool, tool
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

WEB_SEARCH_PATTERNS = (
    re.compile(r"(好玩|景点|旅游|游玩|攻略|去哪|打卡|周边推荐)"),
    re.compile(r"(附近|周边).{0,8}(餐厅|美食|景点|商场|医院|地铁|交通)"),
    re.compile(r"(天气|路况|演出|展览|活动).{0,8}(今天|明天|本周|最近|当前)?"),
)


class WebSearchInput(BaseModel):
    """限制联网搜索问题的长度。"""

    query: str = Field(min_length=2, max_length=500, description="需要联网检索的问题")


class WebSearchSource(BaseModel):
    """网页来源的展示名称与 URL。"""

    title: str
    url: str


class WebSearchResult(BaseModel):
    """供 FAQ Agent 消费的标准化搜索结果。"""

    answer: str
    sources: list[WebSearchSource]


def is_web_search_query(message: str) -> bool:
    """判断问题是否依赖当前网页信息。"""

    return any(pattern.search(message) for pattern in WEB_SEARCH_PATTERNS)


def _build_search_prompt(query: str) -> str:
    """按问题类型约束搜索答案，避免天气问答扩展成旅游推荐。"""

    if "天气" in query:
        task_instruction = (
            "这是天气问题。只回答所问地点和日期的天气，优先给出天气状况、"
            "最高/最低或当前温度、降水概率、风力及气象预警；"
            "可补充一句必要的穿衣或带伞提醒。"
            "不要推荐景点、旅游路线、餐饮或其他未被询问的内容。"
        )
        source_instruction = "优先采用中央气象台或当地气象部门等权威天气信息；"
    else:
        task_instruction = (
            "如果客人询问旅游或周边推荐，可推荐6至8个地点，并按“推荐理由、"
            "适合人群、出行提醒”进行简洁总结。"
        )
        source_instruction = "优先采用景区、文旅部门、地图或可信媒体信息；"

    return (
        "你是酒店礼宾助手。请联网搜索后用中文直接回答客人的问题。"
        "只回答客人明确询问的内容，不复述问题，不寒暄，不主动扩展话题；"
        f"{source_instruction}"
        "说明可能随时间变化的信息，不要编造未查到的数据。"
        f"{task_instruction}"
        "默认用1至3句作答；客人明确要求多个推荐时才使用清单。"
        "回答控制在400字以内。\n"
        f"客人问题：{query}"
    )


def create_qwen_web_search_tool(
    *,
    api_key: str,
    base_url: str,
    model: str,
    client: Any | None = None,
) -> BaseTool:
    """创建带参数 Schema 的 LangChain 搜索工具。"""

    search_client = client or AsyncOpenAI(
        api_key=api_key,
        base_url=base_url,
    )

    @tool("qwen_web_search", args_schema=WebSearchInput)
    async def qwen_web_search(query: str) -> str:
        """使用千问内置网页搜索获取实时旅游、天气和周边服务信息并总结。"""
        response = await search_client.responses.create(
            model=model,
            input=_build_search_prompt(query),
            tools=[{"type": "web_search"}],
            extra_body={"enable_thinking": True},
        )
        # Responses API 将网页来源放在 web_search_call 项中，需要单独提取。
        urls: list[str] = []
        for item in getattr(response, "output", []):
            if getattr(item, "type", "") != "web_search_call":
                continue
            action = getattr(item, "action", None)
            for source in getattr(action, "sources", []) if action else []:
                url = str(getattr(source, "url", ""))
                if url.startswith(("https://", "http://")) and url not in urls:
                    urls.append(url)
        sources = [
            WebSearchSource(
                title=urlparse(url).netloc.removeprefix("www."),
                url=url,
            )
            for url in urls[:5]
        ]
        answer = str(getattr(response, "output_text", "")).strip()
        if not answer:
            raise RuntimeError("千问联网搜索没有返回可用答案")
        return WebSearchResult(answer=answer, sources=sources).model_dump_json()

    return qwen_web_search
