"""Progressive tool disclosure: which tool schemas the model is offered, and when more appear.

A vault with one Core and no plugins publishes ~20 tools; with a collect extension and two
plugins it publishes twice that. Sending every schema on every step spends prompt budget on tools
the turn will never touch and, past a point, makes the model pick the wrong one.

So when the published set is larger than `agent.tool_disclosure_threshold`, the agent mounts the
`core` group plus its own local meta tools, and shows one line per remaining group: the group,
what it can do, and how many tools it holds. The model asks for a group by name; from the next step
its schemas are mounted and its calls are allowed through.

Group membership and the group's own description are never decided here. Both are read from the
trusted registry's `_meta.ark` (`ark_core.contract`), one tool at a time, in `register`: a group's
`disclosure` carries the one sentence shown in the summary and the keywords/regex patterns that
pre-mount it. What this module owns is only the *activation policy* — which deterministic signals
it applies, and how a hidden group's one summary line is rendered. A publisher that declared no
`disclosure` degrades to the generic group name and the URL signal alone; nothing here knows any
publisher's business by name.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field
from typing import Any

from ark_core import contract

#: The agent's own tools, published by this process rather than by MCP. They stay mounted at every
#: size: one loads a Skill body, one asks for a group, one maintains the turn's working plan.
#: Hiding any of them would leave the model no way to reach what it names.
META_TOOL_NAMES = ("ark_load_skill", "ark_enable_toolset", "ark_plan")

#: The disclosure key a publisher uses to mark a group as "never mount by default": its schemas
#: cost nothing until something asks for them, and that stays true below the disclosure threshold.
#: Progressive disclosure alone would mount such a group on a bare vault (nothing is disclosing
#: there), which is exactly the cost this exists to avoid.
#:
#: Membership is read from the registry declaration (`disclosure.on_demand`), never from a list of
#: group names here: which group is optional is the publisher's decision, matching this module's
#: rule that it knows no publisher's business by name. The group is still reachable by every
#: ordinary path — `ark_enable_toolset`, a Skill's `metadata.ark_toolsets`, a declared keyword, or
#: the caller's own explicit pre-mount — so nothing becomes unreachable.
ON_DEMAND_KEY = "on_demand"

#: Tools published by a vault with no extension and no plugin still mount in full below this.
#: A bare vault publishes 18 Core tools plus the three local meta tools (21); adding the video and
#: article extensions and the two bundled plugins reaches 31. The default therefore keeps a
#: typical install fully mounted and only discloses on a genuinely large surface. It is a starting
#: point to be calibrated against real prompt cost and tool-choice quality (spec §7), and it is
#: `[agent] tool_disclosure_threshold` in `ark.toml`.
DEFAULT_TOOL_DISCLOSURE_THRESHOLD = 30

URL = re.compile(r"https?://\S+")
MAX_NAMES_PER_ROW = 8


@functools.lru_cache(maxsize=128)
def _compiled(patterns: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    """Usable regex objects from a declaration, skipping any that will not compile.

    A manifest's patterns are compiled when the plugin is discovered, so an illegal one is already
    a manifest error there. This is the agent's own guard: a turn must not fail because some
    declaration reached it unvalidated (an older process, a hand-edited registry entry).
    """
    usable = []
    for pattern in patterns:
        try:
            usable.append(re.compile(str(pattern)))
        except re.error:
            continue
    return tuple(usable)


@dataclass(frozen=True)
class ToolRef:
    """One published tool, as the trusted registry described it."""

    name: str  # the name the model calls, e.g. `mcp__ark-core__read`
    group: str  # from `_meta.ark`, or `mcp:<server>` for a user-configured external server
    side_effect: str = contract.EXTERNAL_WRITE
    schema: dict[str, Any] = field(default_factory=dict)
    #: What the publishing registry declared its group can do, when it declared anything.
    disclosure: dict[str, Any] | None = None

    @property
    def short(self) -> str:
        """The tool's own name, without the `mcp__<publisher>__` prefix the model sees."""
        return self.name.rsplit("__", 1)[-1]

    @property
    def takes_url(self) -> bool:
        """Whether this tool accepts a URL, which is what makes its group a link target."""
        properties = (self.schema or {}).get("properties") or {}
        return isinstance(properties, dict) and "url" in properties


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
                disclosure=None if external else (declared or {}).get("disclosure"),
            )
        )
    return refs


def _split(group: str) -> tuple[str, str]:
    """`('ext', 'ark-bili')` from `ext:ark-bili`; `('core', '')` from `core`."""
    kind, _, name = group.partition(":")
    return kind, name


def capability_of(group: str, declared: dict[str, Any] | None = None) -> str:
    """One sentence naming what a group is for, from its name plus what its publisher declared."""
    kind, name = _split(group)
    label = _KIND.get(kind, kind)
    detail = str((declared or {}).get("capability") or "").strip()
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
        """The surface the threshold is measured against: everything but an on-demand group.

        An on-demand group is never part of "what this turn would offer once everything mounts", so
        counting it would let two annotation schemas push a bare vault over the disclosure
        threshold and change how every *other* group mounts. That is the opposite of what they
        exist for: they add no cost, so they add no weight either.
        """
        return len(self._default_tools()) + len(META_TOOL_NAMES)

    def _default_tools(self) -> list[str]:
        """Every published tool whose group mounts by default (i.e. not an on-demand group)."""
        return [
            name
            for group, names in self._groups.items()
            if not self.on_demand(group)
            for name in names
        ]

    @property
    def disclosing(self) -> bool:
        """Whether the published set is large enough that only `core` starts mounted."""
        return self.total > self.threshold

    def groups(self) -> list[str]:
        """Every published group, `core` first, then the rest in registration order."""
        return sorted(self._groups, key=lambda group: (group != contract.CORE, list(self._groups).index(group)))

    @property
    def hidden_by_default(self) -> bool:
        """Whether any published group is held back whatever the size of the surface (see above)."""
        return any(self.on_demand(group) for group in self._groups)

    def on_demand(self, group: str) -> bool:
        """Whether `group` may only ever be mounted by being asked for.

        Read from the publishing registry's own declaration (`disclosure.on_demand`), never from
        a list of group names in this module: which of its groups is optional is the publisher's
        call, and a second optional group must not need an agent-side edit to work.
        """
        for name in self._groups.get(group, []):
            declared = self._tools[name].disclosure or {}
            if declared.get(ON_DEMAND_KEY):
                return True
        return False

    def tools_in(self, group: str) -> list[ToolRef]:
        return [self._tools[name] for name in self._groups.get(group, [])]

    # --- what is mounted now ---------------------------------------------------------------
    def mounted_groups(self) -> list[str]:
        """Groups whose schemas go to the model this step.

        Below the threshold everything is mounted except an on-demand group that nothing has asked
        for yet — its whole point is that it costs no schema until something in this turn names it.
        """
        if not self.disclosing:
            return [
                group
                for group in self.groups()
                if not self.on_demand(group) or group in self._mounted
            ]
        return [
            group for group in self.groups() if group == contract.CORE or group in self._mounted
        ]

    def visible(self) -> set[str] | None:
        """The tool names to send as schemas, or None when nothing this turn hides is hidden.

        None is the "send everything" answer, and it is only honest when the two ways of hiding a
        tool agree: disclosure is off *and* no published group is on-demand.
        """
        if not self.disclosing and not self.hidden_by_default:
            return None
        return {name for group in self.mounted_groups() for name in self._groups[group]}

    def available(self, tool_name: str) -> bool:
        """Whether a call to `tool_name` may run now.

        A tool this process never published is not judged here: execution reports its own error,
        and a name that was never hidden is not refused on the agent's guess. This is the check
        made again at execution time, because a model can call a tool it was not just offered.
        """
        if not self.disclosing and not self.hidden_by_default:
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

    def group_disclosure(self, group: str) -> dict[str, Any] | None:
        """What the registry declared for `group`, or None when no tool in it declared anything.

        One group is one publisher's own namespace, so every tool in it states the same group-level
        facts; the first non-empty declaration wins and a later one never overwrites it.
        """
        for name in self._groups.get(group, []):
            declared = self._tools[name].disclosure
            if declared:
                return declared
        return None

    def activate_for(self, text: str) -> list[str]:
        """Pre-mount the groups a deterministic signal in the first message points at.

        Three signals, all cheap and none of them a model call: a URL, a declared feature word, and
        a declared regex pattern. Nothing is mounted on a guess — a message with no signal mounts
        nothing, and the model can still ask for a group itself. What the signals *are* comes from
        the registry's declaration, never from a table kept here: a group that declared nothing gets
        the URL signal only if its own tools take a URL.

        Kept as a convenience over `groups_for` + `activate` for the callers that only ever want
        both. The agent deliberately spells the two apart, so a pre-mount can pass the same
        withheld-group check every other activation passes.
        """
        activated, _ = self.activate(self.groups_for(text))
        return activated

    def groups_for(self, text: str) -> list[str]:
        """The groups `text`'s signals point at, with nothing mounted yet.

        Split out from `activate_for` for one reason: mounting a group is the step that has to be
        filtered by a run's tool policy, and a signal is the one path that can name a group no
        caller ever asked for (a note's *title* is prompt text). Returning the candidates lets the
        caller route them through the same check `ark_enable_toolset` and a Skill's declared groups
        go through, instead of reaching `activate` around it.
        """
        if not text:
            return []
        found: list[str] = []
        if URL.search(text):
            found += [group for group in self._groups if any(t.takes_url for t in self.tools_in(group))]
        for group in self._groups:
            declared = self.group_disclosure(group) or {}
            keywords = tuple(str(word) for word in declared.get("keywords") or () if str(word))
            if any(word in text for word in keywords):
                found.append(group)
                continue
            if any(pattern.search(text) for pattern in _compiled(declared.get("patterns") or ())):
                found.append(group)
        return sorted(dict.fromkeys(found))

    # --- the one line per hidden group -------------------------------------------------------
    def summary_rows(self) -> list[dict[str, Any]]:
        """One row per group whose tools are not mounted: what it is, and how many tools it holds.

        An on-demand group gets no row while the surface is below the threshold: a summary line is
        itself prompt text, and "costs nothing on an ordinary turn" has to include that line. Above
        the threshold it is summarised like any other hidden group, because there the model is
        already reading a list of groups it could open.
        """
        hidden = [
            group
            for group in self.groups()
            if group not in self.mounted_groups() and not (self.on_demand(group) and not self.disclosing)
        ]
        return [
            {
                "group": group,
                "capability": capability_of(group, self.group_disclosure(group)),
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
            f"{tool_name} 属于尚未挂载的工具组 {group}"
            f"（{capability_of(group, self.group_disclosure(group))}）。"
            f"先调用 ark_enable_toolset(groups=[{group!r}]) 激活该组，下一步再调用这个工具。"
        )
