"""Named system sections: the one place the agent's system prompt is assembled.

Each part of the prompt is a named section rendered in a fixed order, so a later step can
*replace* a section (a Skill is mounted once and stays) instead of appending text that repeats
or drifts. Ticket 06 adds the tool-group summary here and ticket 07 adds the projection view;
nothing else concatenates prompt text.
"""

from __future__ import annotations

from typing import Any

from ark_agent.toolsets import tool_group_summary as _render_tool_groups

# `external_mcp` sits next to `standing`: both are context the server assembled before the first
# model request, and both must survive history folding. `working_plan` is the turn's own task
# checklist (`ark_plan` writes it): it lives last so the sections the server assembles come first,
# and like every section here it is never subject to history folding.
SECTION_ORDER = (
    "behavior",
    "standing",
    "external_mcp",
    "skills",
    "tool_groups",
    "active_skills",
    "working_plan",
)

#: The agent's own inline step-planning convention. It belongs to this host's prompt, never to a
#: shared `SKILL.md`: it says how this loop works, not how any task must be done.
DEFAULT_PLANNING_CONVENTION = (
    "## 工作方式\n\n"
    "一次要跨多类动作（检索、读取、写入、外部采集）时，先用一两句短话列出这次要做哪几步，再调用第一批只读工具；"
    "单步就能回答的问题不必列计划。工具调用之间不要重复同样的只读请求，结果够用就作答。"
    "步骤预计超过四五步的长任务，调用 ark_plan 把核对清单与已读锚点写进「当前任务计划」，并随进度更新状态，"
    "避免后半段漏项或重复检索。"
)


class SystemPrompt:
    """An ordered set of named text sections, rendered as one system message."""

    def __init__(self) -> None:
        self._sections: dict[str, str] = {}

    def set(self, name: str, text: str) -> None:
        """Replace the whole section (idempotent: setting it twice does not duplicate it)."""
        if name not in SECTION_ORDER:
            raise ValueError(f"unknown system section {name!r}; the sections are {', '.join(SECTION_ORDER)}")
        if text.strip():
            self._sections[name] = text.strip()
        else:
            self._sections.pop(name, None)

    def get(self, name: str) -> str:
        return self._sections.get(name, "")

    def clear(self, name: str) -> None:
        self.set(name, "")

    def render(self) -> str:
        return "\n\n".join(self._sections[name] for name in SECTION_ORDER if name in self._sections)


def skill_index(skills: list[dict]) -> str:
    """The Skill catalogue: names and descriptions only, plus the rule to load the body first."""
    if not skills:
        return ""
    listing = "\n".join(f"- {skill['name']}: {skill['description']}" for skill in skills)
    return f"""Available Skills:

{listing}

A Skill's description only says when it applies. The body says how the task must be done: which
tools to call, in what order, and what must be written where. Before you act on any request that
matches a Skill, call ark_load_skill with that Skill's name and follow its body. If the user names a
Skill (for example "/summarize notes/a.md"), load that Skill before doing anything else. Never carry
out a Skill's task from its description alone — in particular, do not read or write notes before the
matching Skill is loaded."""


def mounted_skills(bodies: dict[str, str]) -> str:
    """Skill bodies the server already read for this session, kept in the system area.

    They stay here instead of in a tool message: a Skill loaded once must not be reloaded, and
    history folding must never take an operating instruction away.
    """
    if not bodies:
        return ""
    parts = ["## 已装载的 Skill 正文（服务端已读入，不必再调用 ark_load_skill）"]
    for name, body in bodies.items():
        parts.append(f"### /{name}\n\n{body.strip()}")
    return "\n\n".join(parts)


def tool_group_summary(rows: list[dict[str, Any]]) -> str:
    """The `tool_groups` section: one line per group whose schemas are not mounted.

    The renderer lives in `ark_agent.toolsets` with the rest of the disclosure rules; this thin
    wrapper exists so the section is reached through the same module as every other section, and
    so `agent.py` never concatenates prompt text itself.
    """
    return _render_tool_groups(rows)
