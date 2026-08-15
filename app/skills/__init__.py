"""酒店业务 Skill 的运行时注册与权限边界。"""

from app.skills.runtime import (
    SkillManifest,
    SkillRegistry,
    activate_skill,
    assert_tool_allowed,
    skill_registry,
)

__all__ = [
    "SkillManifest",
    "SkillRegistry",
    "activate_skill",
    "assert_tool_allowed",
    "skill_registry",
]
