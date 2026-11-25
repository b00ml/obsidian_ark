"""Progressive tool disclosure: which tool schemas the model is offered, and when more appear.

A vault with one Core and no plugins publishes ~20 tools; with a collect extension and two
plugins it publishes twice that. Sending every schema on every step spends prompt budget on tools
the turn will never touch and, past a point, makes the model pick the wrong one.

So when the published set is larger than `agent.tool_disclosure_threshold`, the agent mounts the
`core` group plus its own two local meta tools, and shows one line per remaining group: the group,
what it can do, and how many tools it holds. The model asks for a group by name; from the next step
its schemas are mounted and its calls are allowed through.

Group membership is never decided here. It is read from the trusted registry's `_meta.ark`
(`ark_core.contract`), one tool at a time, in `register`. What this module owns is only the
*activation* policy: which deterministic signals pre-mount a group, and what a hidden group's one
summary line says.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ark_core import contract

#: The agent's own tools, published by this process rather than by MCP. They stay mounted at every
#: size: one loads a Skill body, the other asks for a group. Hiding either would leave the model no
#: way to get more tools.
META_TOOL_NAMES = ("ark_load_skill", "ark_enable_toolset")

#: Tools published by a vault with no extension and no plugin still mount in full below this.
#: A bare vault publishes 18 Core tools plus the two local meta tools (20); adding the video and
#: article extensions and the two bundled plugins reaches 30. The default therefore keeps a
#: typical install fully mounted and only discloses on a genuinely large surface. It is a starting
#: point to be calibrated against real prompt cost and tool-choice quality (spec §7), and it is
#: `[agent] tool_disclosure_threshold` in `ark.toml`.
DEFAULT_TOOL_DISCLOSURE_THRESHOLD = 30

URL = re.compile(r"https?://\S+")
BV_ID = re.compile(r"\bBV[0-9A-Za-z]{10}\b")
MAX_NAMES_PER_ROW = 8


@dataclass(frozen=True)
class ToolRef:
    """One published tool, as the trusted registry described it."""

    name: str  # the name the model calls, e.g. `mcp__ark-core__read`
    group: str  # from `_meta.ark`, or `mcp:<server>` for a user-configured external server
    side_effect: str = contract.EXTERNAL_WRITE
    schema: dict[str, Any] = field(default_factory=dict)

    @property
    def short(self) -> str:
        """The tool's own name, without the `mcp__<publisher>__` prefix the model sees."""
        return self.name.rsplit("__", 1)[-1]

    @property
    def takes_url(self) -> bool:
        """Whether this tool accepts a URL, which is what makes its group a link target."""
        properties = (self.schema or {}).get("properties") or {}
        return isinstance(properties, dict) and "url" in properties


@dataclass(frozen=True)
class GroupHint:
    """What the agent knows about a group it did not define: its sentence and its signals.

    This is a *description* of a known publisher, not a membership list: which tools belong to the
    group still comes from the registry. An unknown group simply gets the generic sentence.
    """

    capability: str = ""
    video: bool = False  # a BV id belongs to this group
    keywords: tuple[str, ...] = ()


#: The built-in extensions and bundled plugins, by group name. A group absent from here is still
#: disclosed and still activatable — it just says less about itself.
GROUP_HINTS: dict[str, GroupHint] = {
    "ext:ark-article": GroupHint(
        capability="抓取网页与公众号文章正文",
        keywords=("公众号", "文章", "网页"),
    ),
    "ext:ark-bili": GroupHint(
        capability="读取 B 站视频元信息与字幕、启动本地转写",
        video=True,
        keywords=("视频", "字幕", "转写"),
    ),
    "plugin:collect": GroupHint(
        capability="把链接提交到共享采集列表并查询处理状态",
        keywords=("采集", "收藏", "加入 Collect"),
    ),
    "plugin:tasks": GroupHint(
        capability="任务清单、今日到期与逾期",
        keywords=("任务", "待办", "到期", "逾期"),
    ),
}

_KIND = {"core": "Core 基础工具", "ext": "采集扩展", "plugin": "插件", "mcp": "外部 MCP 服务器"}


def read_published(
    tools: list[Any], *, prefix: str, external: bool = False
) -> list[ToolRef]:
    """One `ToolRef` per published tool, taking membership from the registry that published it.

    A tool from the trusted in-process registry carries its authoritative `(side_effect, group)` in
    `_meta.ark`. A tool from a user-configured external `mcp.json` server declares its own metadata,
    which is never trusted: it is `external_write` under `mcp:<server>`, and `prefix` already names
    that server (`mcp__<server>__`). A registry tool that declared nothing is still grouped by the
    publisher that served it — that is a fact about where it came from, not a guess about what it does.
    """
    refs: list[ToolRef] = []
    for tool in tools:
        declared = None if external else contract.parse(getattr(tool, "meta", None))
        if external:
            group = "mcp:" + prefix.removeprefix("mcp__").removesuffix("__")
        else:
            group = (declared or {}).get("group") or contract.CORE
        refs.append(
            ToolRef(
                name=f"{prefix}{tool.name}",
                group=group,
                side_effect=(declared or {}).get("side_effect", contract.EXTERNAL_WRITE),
                schema=getattr(tool, "input_schema", None) or {},
            )
        )
    return refs


def _split(group: str) -> tuple[str, str]:
    """`('ext', 'ark-bili')` from `ext:ark-bili`; `('core', '')` from `core`."""
    kind, _, name = group.partition(":")
    return kind, name


def capability_of(group: str) -> str:
    """One sentence naming what a group is for, from the group name and the known-publisher table."""
    kind, name = _split(group)
    label = _KIND.get(kind, kind)
    detail = GROUP_HINTS.get(group, GroupHint()).capability
    head = f"{label} {name}".strip()
    return f"{head}：{detail}" if detail else head


def tool_group_summary(rows: list[dict[str, Any]]) -> str:
    """The system-area section listing the groups whose schemas are not mounted."""
    if not rows:
        return ""
    lines = [
        "## 未激活的工具组",
        "",
        "下面这些工具组这一步没有挂载 schema，所以暂时调用不了。需要其中任何一组时，"
        "先调用 `ark_enable_toolset`（groups 填组名），下一步起该组的工具就会出现在工具列表里。"
        "只是回答问题、不需要这些能力时，不必激活任何组。",
        "",
    ]
    for row in rows:
        names = "、".join(row["tools"][:MAX_NAMES_PER_ROW])
        if len(row["tools"]) > MAX_NAMES_PER_ROW:
            names += " 等"
        lines.append(f"- {row['group']}（{row['count']} 个工具）：{row['capability']}。工具：{names}")
    return "\n".join(lines)


class ToolDisclosure:
    """The published tools of one turn, the disclosure threshold, and what is currently mounted."""

    def __init__(self, threshold: int | None = None):
        self.threshold = int(threshold) if threshold and int(threshold) > 0 else DEFAULT_TOOL_DISCLOSURE_THRESHOLD
        self._tools: dict[str, ToolRef] = {}
        self._groups: dict[str, list[str]] = {}  # group -> tool names, in registration order
        self._mounted: list[str] = []

    # --- the published surface ---------------------------------------------------------------
    def register(self, tools: list[ToolRef]) -> None:
        """Record what the trusted registry published, keeping the order it published in."""
        for tool in tools:
            if tool.name in self._tools:
                continue
            self._tools[tool.name] = tool
            self._groups.setdefault(tool.group, []).append(tool.name)

    @property
    def total(self) -> int:
        """Every tool this turn could offer once all groups are mounted, local meta tools included."""
        return len(self._tools) + len(META_TOOL_NAMES)

    @property
    def disclosing(self) -> bool:
        """Whether the published set is large enough that only `core` starts mounted."""
        return self.total > self.threshold

    def groups(self) -> list[str]:
        """Every published group, `core` first, then the rest in registration order."""
        return sorted(self._groups, key=lambda group: (group != contract.CORE, list(self._groups).index(group)))

    def tools_in(self, group: str) -> list[ToolRef]:
        return [self._tools[name] for name in self._groups.get(group, [])]

    # --- what is mounted now ---------------------------------------------------------------
    def mounted_groups(self) -> list[str]:
        """Groups whose schemas go to the model this step."""
        if not self.disclosing:
            return self.groups()
        return [group for group in self.groups() if group == contract.CORE or group in self._mounted]

    def visible(self) -> set[str] | None:
        """The tool names to send as schemas, or None when disclosure is off and nothing is hidden."""
        if not self.disclosing:
            return None
        return {name for group in self.mounted_groups() for name in self._groups[group]}

    def available(self, tool_name: str) -> bool:
        """Whether a call to `tool_name` may run now.

        A tool this process never published is not judged here: execution reports its own error,
        and a name that was never hidden is not refused on the agent's guess. This is the check
        made again at execution time, because a model can call a tool it was not just offered.
        """
        if not self.disclosing:
            return True
        tool = self._tools.get(tool_name)
        if tool is None:
            return True
        return tool.group in self.mounted_groups()

    # --- activation -------------------------------------------------------------------------
    def activate(self, groups: list[str]) -> tuple[list[str], list[str]]:
        """Mount `groups`; returns (what was mounted, what nobody publishes).

        Only a published group can be mounted: a Skill or a caller may name a group whose
        extension failed to start, and an empty group must not be reported as available.
        """
        known = set(self._groups)
        activated: list[str] = []
        unknown: list[str] = []
        for group in groups:
            if group not in known:
                unknown.append(group)
                continue
            if group not in self._mounted:
                self._mounted.append(group)
            activated.append(group)
        return activated, unknown

    def activate_for(self, text: str) -> list[str]:
        """Pre-mount the groups a deterministic signal in the first message points at.

        Three signals, all cheap and none of them a model call: a URL, a BV id, and the feature
        words of a known publisher. Nothing is mounted on a guess — a message with no signal
        mounts nothing, and the model can still ask for a group itself.
        """
        if not text:
            return []
        found: list[str] = []
        if URL.search(text):
            found += [group for group in self._groups if any(t.takes_url for t in self.tools_in(group))]
        bv = bool(BV_ID.search(text))
        for group in self._groups:
            hint = GROUP_HINTS.get(group)
            if hint is None:
                continue
            if bv and hint.video:
                found.append(group)
            if any(word in text for word in hint.keywords):
                found.append(group)
        activated, _ = self.activate(sorted(dict.fromkeys(found)))
        return activated

    # --- the one line per hidden group -------------------------------------------------------
    def summary_rows(self) -> list[dict[str, Any]]:
        """One row per group whose tools are not mounted: what it is, and how many tools it holds."""
        hidden = [group for group in self.groups() if group not in self.mounted_groups()]
        return [
            {
                "group": group,
                "capability": capability_of(group),
                "count": len(self._groups[group]),
                "tools": [self._tools[name].short for name in self._groups[group]],
            }
            for group in hidden
        ]

    def missing_message(self, tool_name: str) -> str:
        """What to tell the model when it calls a tool whose group is not mounted."""
        tool = self._tools.get(tool_name)
        group = tool.group if tool else ""
        return (
            f"{tool_name} 属于尚未挂载的工具组 {group}（{capability_of(group)}）。"
            f"先调用 ark_enable_toolset(groups=[{group!r}]) 激活该组，下一步再调用这个工具。"
        )
