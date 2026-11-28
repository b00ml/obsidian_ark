"""The named system sections: the tool-group summary joins them, and the order is fixed.

The system prompt is assembled in one place. A section is *replaced*, never appended, so a group
activated mid-turn does not leave two copies of anything behind.
"""

import pytest

from ark_agent.system import (
    DEFAULT_PLANNING_CONVENTION,
    SECTION_ORDER,
    SystemPrompt,
    mounted_skills,
    tool_group_summary,
)


ROWS = [
    {"group": "ext:ark-bili", "capability": "读取 B 站视频元信息与字幕", "count": 4, "tools": ["bili_meta"]},
]


def test_the_tool_group_summary_is_a_named_section_between_the_index_and_the_bodies():
    # `external_mcp` is the third piece of server-assembled context: it belongs beside `standing`
    # for the same reason - built before the first request, and it has to survive folding.
    # `working_plan` is the turn's task checklist; it comes after the Skill bodies so the sections
    # the server assembles always read first.
    assert SECTION_ORDER == (
        "behavior", "standing", "external_mcp", "skills", "tool_groups", "active_skills",
        "working_plan")


def test_a_group_summary_renders_between_the_skill_index_and_the_mounted_bodies():
    prompt = SystemPrompt()
    prompt.set("standing", "## 常驻层\n\n- 记忆")
    prompt.set("skills", "Available Skills:\n\n- ask: x")
    prompt.set("tool_groups", tool_group_summary(ROWS))
    prompt.set("active_skills", mounted_skills({"ask": "BODY MARKER"}))

    text = prompt.render()

    assert text.index("## 常驻层") < text.index("Available Skills") < text.index("ext:ark-bili")
    assert text.index("ext:ark-bili") < text.index("BODY MARKER")


def test_setting_a_section_twice_replaces_it_instead_of_appending():
    prompt = SystemPrompt()

    prompt.set("tool_groups", "first")
    prompt.set("tool_groups", "second")

    assert prompt.render() == "second"


def test_an_empty_section_leaves_no_blank_gap():
    prompt = SystemPrompt()
    prompt.set("standing", "A")
    prompt.set("tool_groups", "")
    prompt.set("active_skills", "B")

    assert prompt.render() == "A\n\nB"


def test_an_unknown_section_name_is_refused():
    with pytest.raises(ValueError, match="unknown system section"):
        SystemPrompt().set("improvised", "text")


def test_an_empty_summary_clears_the_section_it_replaced():
    """Disclosure off, or every group mounted: the section must disappear, not linger as text."""
    prompt = SystemPrompt()
    prompt.set("tool_groups", tool_group_summary(ROWS))
    prompt.set("tool_groups", tool_group_summary([]))

    assert prompt.get("tool_groups") == ""
    assert "ext:ark-bili" not in prompt.render()


def test_the_planning_convention_is_one_short_paragraph_the_host_owns():
    """It belongs to this agent's prompt, never to a shared SKILL.md: it is how *this* host works."""
    assert "计划" in DEFAULT_PLANNING_CONVENTION
    assert len(DEFAULT_PLANNING_CONVENTION) < 400
