"""One sentence a person can decide on, from a tool call.

A confirmation card that shows raw JSON asks the reader to parse an API call before they can tell
what it will do to their notes. This module turns the same call into the sentence they would have
written themselves ("会写入 笔记/三体.md"), so approving is a decision about the vault, not about a
payload.

Pure and dependency-free on purpose: it is the wording, not the mechanism.
"""

from __future__ import annotations

from typing import Any

MAX_VALUE = 60


def _short(value: Any, limit: int = MAX_VALUE) -> str:
    text = str(value).replace("\n", " ").strip()
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def _path(arguments: dict) -> str:
    """The note a call acts on, under any of the names the tools use."""
    for key in ("path", "file", "target", "note"):
        value = arguments.get(key)
        if isinstance(value, str) and value != "":
            return value
    return "笔记"


def describe_action(tool: str, arguments: dict) -> str:
    """Describe what `tool` will do, in the user's terms."""
    # An external MCP tool is the case the card exists for: it is not on the trusted list, and the
    # sentence should say so rather than pretend it is one of ours.
    if tool.startswith("mcp__"):
        parts = tool.split("__")
        if len(parts) >= 3 and parts[1] != "ark-core":
            return f"会调用外部工具 {parts[1]}/{parts[2]}（不在免确认名单）"
        tool = parts[-1]

    path = _path(arguments)

    if tool == "write":
        return f"会写入 {path}（覆盖/新建）"
    if tool == "patch":
        return f"会修改 {path} 的正文"
    if tool == "set_props":
        # `set_props` takes its keys inside a `props` object; name those, not the wrapper.
        props = arguments.get("props")
        if isinstance(props, dict) and props:
            keys = list(props)
        else:
            keys = [key for key in arguments if key not in {"path", "file", "target", "note", "props"}]
        if not keys:
            return f"会改 {path} 的 frontmatter"
        return f"会改 {path} 的 frontmatter：{', '.join(keys)}"
    if tool == "move":
        source = arguments.get("from") or arguments.get("source") or arguments.get("path") or "原位置"
        target = arguments.get("to") or arguments.get("target") or "新位置"
        return f"会把 {_short(source)} 移到 {_short(target)}"
    if tool == "undo":
        commit = arguments.get("commit") or arguments.get("sha") or ""
        return f"会撤销快照 {_short(str(commit)[:7])}" if commit else "会撤销最近的快照"
    if tool == "remember":
        text = arguments.get("text")
        return f"会记下一条记忆：{_short(text)}" if text else "会记下一条记忆"
    if tool in {"confirm", "edit", "forget"}:
        entry = arguments.get("id") or arguments.get("memory_id")
        return f"会改记忆条目 {_short(entry)}" if entry else "会改一条记忆"
    if tool == "ark_load_skill":
        return f"会载入技能 {_short(arguments.get('name', ''))}"
    if tool == "recall" or tool == "search_memory":
        return "会检索记忆"
    if tool == "search":
        return f"会检索笔记：{_short(arguments.get('query', ''))}"
    if tool == "read":
        return f"会读取 {path}"
    if tool == "links":
        return f"会查看 {path} 的双链"
    if tool == "history":
        return "会查看快照历史"
    if tool == "checkpoint":
        return "会存档这次对话的进度"
    if tool == "resume":
        return "会续接已存档的进度"

    return f"会调用 {tool}"
