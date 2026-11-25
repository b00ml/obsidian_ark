"""The standing layer and the explicit slash Skill: what a session starts with.

`resume` (ark-core) already knows how to build the layer — confirmed memory, the chosen thread's
five sections, pending updates, and the enabled plugins' contexts, all fitted to a budget. This
module is the agent side: it calls `resume` once before the first model request, keeps the thread
`rev` it was given, and renders the result as one named system section.

Two rules come straight from the design (§5.4, §4.2):

- `inferred` memory never reaches the standing layer; `resume` returns only `confirmed` entries,
  and nothing here adds anything else.
- With more than one active thread the layer carries the candidate list and no `rev`: the user
  picks the thread, the server never guesses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ark_agent.skills import load_skill

# `/<skill_name>` at the very start of a message; a path-looking "/notes/a.md" is not a Skill name.
SLASH = re.compile(r"^/([A-Za-z0-9][A-Za-z0-9_-]*)(?=\s|$)")
DEFAULT_STANDING_BUDGET = 2000


@dataclass
class Standing:
    """One `resume` result, kept for the session: what to inject and the `rev` to save with."""

    thread: str | None = None
    title: str = ""
    rev: str | None = None
    state: dict[str, str] = field(default_factory=dict)
    memory: list[dict[str, str]] = field(default_factory=list)
    plugins: list[dict[str, str]] = field(default_factory=list)
    pending: list[dict[str, Any]] = field(default_factory=list)
    candidates: list[dict[str, str]] = field(default_factory=list)
    truncated: list[str] = field(default_factory=list)

    @classmethod
    def from_resume(cls, data: dict[str, Any]) -> "Standing":
        thread = data.get("thread") or {}
        slug = thread.get("slug")
        return cls(
            thread=slug,
            title=thread.get("title") or slug or "",
            rev=data.get("rev"),
            state=data.get("state") or {},
            memory=data.get("memory") or [],
            plugins=data.get("plugins") or [],
            pending=data.get("pending") or [],
            candidates=data.get("candidates") or [],
            truncated=data.get("truncated") or [],
        )

    def render(self) -> str:
        """The standing layer as system text."""
        parts = ["## 常驻层（服务端已在首轮预装配；需要更多时再调 resume 加大 budget）"]
        if self.memory:
            parts.append("### 已确认的长期记忆\n\n" + "\n".join(f"- {entry['text']}" for entry in self.memory))
        if self.thread:
            parts.append(self._render_thread())
        elif self.candidates:
            parts.append(self._render_candidates())
        else:
            parts.append("### 话题线程\n\n当前没有活跃的话题线程：这是一次新话题的开头。")
        if self.plugins:
            parts.append("### 已启用插件的今日上下文\n\n" + "\n\n".join(
                f"[{plugin['name']}]\n{plugin['text']}" for plugin in self.plugins))
        if self.truncated:
            parts.append(f"（常驻层因预算截断：{', '.join(self.truncated)}；需要完整内容时再调 resume。）")
        return "\n\n".join(parts)

    def _render_thread(self) -> str:
        lines = [f"### 当前话题线程：{self.title}\n\n- thread: {self.thread}\n- rev: {self.rev}"]
        if self.pending:
            lines.append(
                f"有 {len(self.pending)} 条待合并更新：其他宿主基于旧 rev 保存的改动，未写入下面的断点。"
                f"先并列给用户看，合并后再用当前 rev 保存并把它们的 id 放进 resolves。")
        body = "\n\n".join(f"## {name}\n\n{content}".rstrip()
                           for name, content in self.state.items() if content.strip())
        if body:
            lines.append(body)
        lines.append("保存本线程进度时 base_rev 填上面的 rev；本轮 checkpoint 或 undo 之后 rev 会变，"
                     "以最新的为准（撤销后须重新 resume 取新 rev）。")
        return "\n\n".join(lines)

    def _render_candidates(self) -> str:
        rows = "\n".join(
            f"- {candidate['slug']} | {candidate['title']} | 更新于 {candidate.get('updated') or '未知'} "
            f"| 待合并 {candidate.get('pending', '0')} 条"
            for candidate in self.candidates)
        return ("### 活跃话题线程（未自动绑定）\n\n"
                "有多个活跃话题线程，服务端没有替你选，也没有给出任何一个线程的 rev。通用独立问题可以直接回答；"
                "涉及接续某个话题时，先把下面这份候选列表给用户，先问用户选哪一个，"
                "用户选定后再调 resume(thread=...)。\n\n" + rows)


def slash_skill(text: str, skills: list[dict]) -> tuple[str, str] | None:
    """(name, body) when the message starts with `/<known skill>`, else None."""
    if not text:
        return None
    match = SLASH.match(text.lstrip())
    if not match:
        return None
    name = match.group(1)
    if name not in {skill["name"] for skill in skills}:
        return None
    return name, load_skill(name, skills)
