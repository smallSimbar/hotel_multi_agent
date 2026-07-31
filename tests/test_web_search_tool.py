"""验证千问联网搜索工具的输入、来源提取和结果结构。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from langchain_core.tools import BaseTool

from app.tools.web_search import create_qwen_web_search_tool


class FakeResponses:
    def __init__(self) -> None:
        self.last_request: dict | None = None

    async def create(self, **kwargs):
        self.last_request = kwargs
        source = SimpleNamespace(url="https://example.com/changsha")
        action = SimpleNamespace(sources=[source])
        output = [SimpleNamespace(type="web_search_call", action=action)]
        return SimpleNamespace(output=output, output_text="长沙景点测试总结")


class FakeClient:
    def __init__(self) -> None:
        self.responses = FakeResponses()


def test_web_search_is_langchain_tool_with_sources() -> None:
    client = FakeClient()
    search_tool = create_qwen_web_search_tool(
        api_key="test-key",
        base_url="https://example.com/v1",
        model="qwen3.7-max",
        client=client,
    )
    result = asyncio.run(search_tool.ainvoke({"query": "长沙有哪些好玩的"}))
    assert isinstance(search_tool, BaseTool)
    assert search_tool.name == "qwen_web_search"
    assert "长沙景点测试总结" in result
    assert "https://example.com/changsha" in result
    assert "推荐6至8个地点" in client.responses.last_request["input"]


def test_weather_search_prompt_excludes_travel_recommendations() -> None:
    client = FakeClient()
    search_tool = create_qwen_web_search_tool(
        api_key="test-key",
        base_url="https://example.com/v1",
        model="qwen3.7-max",
        client=client,
    )

    asyncio.run(search_tool.ainvoke({"query": "长沙今天天气怎么样"}))

    prompt = client.responses.last_request["input"]
    assert "最高/最低或当前温度" in prompt
    assert "不要推荐景点、旅游路线、餐饮" in prompt
    assert "推荐6至8个地点" not in prompt
