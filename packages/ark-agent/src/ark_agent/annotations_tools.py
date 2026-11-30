"""The agent's own annotation tools: read a note's review remarks, and settle them in one write.

Two claims decide every design choice here.

**They are not MCP tools.** `ark_core` publishes nothing annotation-shaped, so no external host
(`ark mcp` client, a QQ bot, a terminal) ever sees them (ADR 0005). They live in this process, are
declared in `confirmation.INPROCESS_TOOLS`, and are offered to the model exactly like the meta
tools — except that they are *not* meta tools: the `on_demand` flag in this module's disclosure
keeps their group unmounted until something in the turn names it, so an ordinary conversation pays
no schema for them.

**`resolve` is a vault write, not a bookkeeping call.** It goes through `history.commit_paths`
inside the turn's operation, which is what puts the note's new text and the annotation file's new
statuses in *one* undoable snapshot: `undo` then restores both, reopening everything the turn
settled. A tool that wrote the annotation file directly would silently escape that snapshot.

The schemas are hand-written for the same reason the meta tools' are: nothing publishes them, so
nothing generates them. `toolsets.read_published` reads this module's `ToolRef`s like any other
publisher's, which is what makes the group's mounting rules the registry's, not this module's.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ark_core import annotations, contract
from ark_core.history import commit_paths
from ark_core.paths import PathGuardError, resolve_in_vault

#: The lazy private group both tools belong to. `on_demand` in the disclosure below is what keeps
#: it unmounted; the agent names no group anywhere.
GROUP = "annotations"

#: What the hidden group's one summary line says. The words are also the pre-mount signals the
#: panel's two buttons produce ("把这几条批注改一下"), so a revise turn mounts the group before
#: the model's first step instead of spending a step asking for it. `on_demand` is the publisher
#: (this module) declaring that the group must never mount by default — the agent reads that
#: declaration instead of carrying a list of group names.
DISCLOSURE = {
    "capability": "读取一篇笔记的审稿批注，并按条目核销或保留（可写 Agent 备注）",
    "keywords": ("批注", "改稿", "revise"),
    "patterns": (r"审稿(意见|批注)",),
    "on_demand": True,
}

LIST_TOOL = "ark_annotations_list"
RESOLVE_TOOL = "ark_annotations_resolve"

#: Both names, for the dispatch table in the agent's tool executor. Not `META_TOOL_NAMES`: these
#: are mounted on demand, and `_parallel_batch` treats a meta tool as "answers this step, so never
#: concurrent" — which would serialize the read that must run beside `outline`.
NAMES = (LIST_TOOL, RESOLVE_TOOL)

_LIST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": "笔记的 vault 相对路径，例如 笔记/长文.md",
        },
        "status": {
            "type": "string",
            "enum": ["open", "resolved", "all"],
            "description": "按状态筛选，默认只列未解决（open）",
        },
    },
    "required": ["path"],
}

_RESOLVE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": "笔记的 vault 相对路径，与批注读取时同一个路径",
        },
        "resolutions": {
            "type": "array",
            "description": (
                "要核销或保留的批注，一次传完整列表：已落到正文的填 status=resolved，"
                "查证存疑或不改的填 status=open 并写明 agent_note"
            ),
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "批注 id，来自 ark_annotations_list"},
                    "status": {
                        "type": "string",
                        "enum": ["open", "resolved"],
                        "description": "resolved = 已处理；open = 仍待处理",
                    },
                    "agent_note": {
                        "type": "string",
                        "description": (
                            "给用户看的一句结论，例如「查证不到出处，先保留」。"
                            "留在 open 的条目必须写；不传表示不改动已有备注"
                        ),
                    },
                },
                "required": ["id", "status"],
            },
        },
    },
    "required": ["path", "resolutions"],
}

_DESCRIPTIONS = {
    LIST_TOOL: (
        "读取一篇笔记的审稿批注（默认只列未解决的），每条带 id、意图标签、原文引用、"
        "当前行区间与 drifted 标记。改稿前先读它，再读大纲。"
    ),
    RESOLVE_TOOL: (
        "批量核销批注：把已落到正文的条目标为 resolved，把查证存疑或暂不改的条目留在 open "
        "并写一句 agent_note。正文改完之后立刻调用，与本轮正文修改落在同一个可撤销快照里。"
    ),
}


def published() -> list[dict[str, Any]]:
    """The two tools as a publisher describes them: name, schema, description, trusted contract.

    Handed to `toolsets.read_published`-shaped code, so membership, side effect and disclosure all
    come from the declaration below rather than from a table in the agent.
    """
    return [
        {
            "name": LIST_TOOL,
            "description": _DESCRIPTIONS[LIST_TOOL],
            "input_schema": _LIST_SCHEMA,
            "meta": contract.contract(contract.READ, GROUP, disclosure=DISCLOSURE),
        },
        {
            "name": RESOLVE_TOOL,
            "description": _DESCRIPTIONS[RESOLVE_TOOL],
            "input_schema": _RESOLVE_SCHEMA,
            "meta": contract.contract(contract.VAULT_WRITE, GROUP, disclosure=DISCLOSURE),
        },
    ]


_STATUS_LABEL = {"open": "未解决", "resolved": "已解决", "all": ""}


def read(vault: Path, arguments: dict[str, Any]) -> tuple[str, bool]:
    """`ark_annotations_list`: (text for the model, success).

    The same rows `GET /v1/annotations` answers with, in the same order, because both call
    `ark_core.annotations.describe_note`: the panel and the revising model must not be looking at
    two different line ranges for the same remark.
    """
    path = arguments.get("path")
    if not isinstance(path, str) or not path.strip():
        return "Error: path is required", False
    status = arguments.get("status") or "open"
    if status not in ("open", "resolved", "all"):
        return f"Error: status must be open, resolved or all, got {status!r}", False
    # The path guard, not a cast: `../outside.md` and `ark/annotations/x.json` are refused here for
    # the same reason the HTTP route refuses them.
    try:
        note_path = resolve_in_vault(vault, path.strip()).relative_to(vault.resolve()).as_posix()
    except PathGuardError as error:
        return f"Error: {error}", False
    if not (vault / note_path).is_file():
        return f"Error: note not found: {path}", False
    try:
        items = annotations.describe_note(vault, note_path, status=status)
    except ValueError as error:
        return f"Error: {error}", False
    if not items:
        return f"{note_path}：没有{_STATUS_LABEL[status]}批注。", True
    return _render(note_path, status, items), True


def _render(note_path: str, status: str, items: list[dict[str, Any]]) -> str:
    """One remark per block: what it points at, what it asks for, and where it is now.

    Deliberately not JSON: the model reads this as a work order, and the ids are the only
    machine-shaped part it has to echo back in `ark_annotations_resolve`.
    """
    lines = [f"{note_path}：{len(items)} 条{_STATUS_LABEL[status]}批注"]
    for item in items:
        anchor = item.get("anchor") if isinstance(item.get("anchor"), dict) else {}
        heading = anchor.get("heading")
        label = annotations.TAG_LABELS.get(item["tag"], item["tag"])
        where = []
        if isinstance(heading, str) and heading:
            where.append(f"所在章节：{heading}")
        span = item.get("line_range")
        if isinstance(span, list) and len(span) == 2:
            where.append(f"当前第 {span[0]}–{span[1]} 行" if span[0] != span[1] else f"当前第 {span[0]} 行")
        if item.get("drifted"):
            where.append("原文已变动：只能按章节参考，不要当作原句去改")
        lines.append("")
        lines.append(f"- id：{item['id']}  状态：{item['status']}  意图：{label}")
        if where:
            lines.append(f"  {' · '.join(where)}")
        exact = anchor.get("exact")
        if isinstance(exact, str) and exact.strip():
            lines.append(f"  原文：「{exact}」")
        lines.append(f"  批注：{item.get('comment', '')}")
        note = item.get("agent_note")
        if isinstance(note, str) and note:
            lines.append(f"  Agent 备注：{note}")
    return "\n".join(lines)


def resolve(
    vault: Path,
    note_path: str,
    resolutions: Any,
    *,
    config,
    host: str = "ark-agent",
) -> tuple[str, bool]:
    """`ark_annotations_resolve`: settle or keep remarks, as one committed vault write.

    The write is `annotations.set_states` inside `history.commit_paths`, so it joins the turn's
    operation: the note's new text and this file's new statuses become one snapshot, and `undo`
    restores both. Called with no operation active (a plugin, a bare HTTP caller) it commits on
    its own, which is the same rule every other write tool follows.

    The annotation file is always named in `rels`, even when this call creates it — that is what
    lets `_stageable` include a file git has never seen, so the first resolution on a note is
    undoable too.
    """
    if not isinstance(resolutions, list) or not resolutions:
        return "Error: resolutions must be a non-empty list", False
    # The same path guard `list` applies, for the same reason: a written path must be a real
    # note inside the vault. `normalize_note_path` alone only normalises the string — it would
    # happily accept `../outside.md` and let a resolution commit an envelope for a path that is
    # not a note at all.
    try:
        rel = resolve_in_vault(vault, note_path.strip()).relative_to(vault.resolve()).as_posix()
    except PathGuardError as error:
        return f"Error: {error}", False
    if not (vault / rel).is_file():
        return f"Error: note not found: {note_path}", False
    result: dict[str, Any] = {}

    def apply() -> None:
        result.update(annotations.set_states(vault, rel, resolutions))

    try:
        commit_paths(
            config,
            host,
            "annotations_resolve",
            rel,
            [annotations.annotation_rel(rel)],
            apply,
        )
    except Exception as error:  # a refused write is reported, never invented as success
        return f"Error: {error}", False
    return _resolution_receipt(rel, result), True


def _resolution_receipt(note_path: str, result: dict[str, Any]) -> str:
    """What the model reads back: how many settled, how many kept, and what was skipped.

    Compact on purpose — the claim it has to be able to check is "the ids I sent are settled",
    and the panel is what shows the user the rest.
    """
    updated = result.get("updated") or []
    settled = [item for item in updated if item.get("status") == "resolved"]
    kept = [item for item in updated if item.get("status") == "open"]
    lines = [
        f"{note_path}：已核销 {len(settled)} 条，保留 {len(kept)} 条，"
        f"仍有 {result.get('open_remaining', 0)} 条未解决。"
    ]
    for item in kept:
        note = item.get("agent_note")
        lines.append(f"- 保留 {item['id']}：{note if note else '（未写备注）'}")
    skipped = result.get("skipped") or []
    if skipped:
        lines.append("未生效：" + "；".join(f"{row['id']}（{row['reason']}）" for row in skipped))
    return "\n".join(lines)
