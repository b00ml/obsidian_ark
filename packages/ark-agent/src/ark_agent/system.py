"""Named system sections: the one place the agent's system prompt is assembled.

Each part of the prompt is a named section rendered in a fixed order, so a later step can
*replace* a section (a Skill is mounted once and stays) instead of appending text that repeats
or drifts. Ticket 06 adds the tool-group summary here and ticket 07 adds the projection view;
nothing else concatenates prompt text.
"""

from __future__ import annotations

SECTION_ORDER = ("standing", "external_mcp", "skills", "active_skills")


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
