"""验证所有生成式 Agent 共用的精准回答边界。"""

from app.core.agent_router import scoped_system_prompt


def test_scoped_system_prompt_forbids_unrequested_expansion() -> None:
    prompt = scoped_system_prompt("你是酒店助手。")

    assert prompt.startswith("你是酒店助手。")
    assert "只回答客人当前明确提出的问题" in prompt
    assert "不主动推荐景点、路线、餐饮" in prompt
    assert "优先用1至3句直接作答" in prompt
