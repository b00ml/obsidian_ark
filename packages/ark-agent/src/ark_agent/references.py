"""Note references the turn has touched, for the `ark.references` SSE event.

When a trusted read-only tool settles with note paths in hand, the server extracts one
`{path, title?, section?}` per note, dedupes by `path` across the whole turn, and pushes every
first-seen batch to the client before the answer body starts streaming. The fields are exactly
what the tool reported — a `search` hit carries its title and section breadcrumb, a `read`
carries only the path it read — and a field with nothing to say is left out, not filled in.
"""

from __future__ import annotations

import json

#: The trusted read-only tools whose receipts can name notes. The tool name arrives prefixed
#: (`mcp__ark-core__search`); the short tail is what membership is judged on, and the caller
#: still verifies the trusted registry declared the tool `read`.
REFERENCE_TOOLS = frozenset({"search", "recall", "read", "outline", "query_notes"})


def reference_tool_of(tool: str) -> str:
    """`mcp__ark-core__search` → `search`; an unprefixed name passes through."""
    return tool.rsplit("__", 1)[-1]


def _json_docs(text: str) -> list:
    """Every JSON document in a receipt: one, or a row of them joined by newlines.

    A list-returning tool answers one content item per element, so a `search` receipt is JSON
    lines rather than one array. Anything that does not parse is skipped, not raised: a receipt
    that failed to parse cannot name notes.
    """
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        data = None
    if isinstance(data, (dict, list)):
        return [data]
    docs: list = []
    decoder = json.JSONDecoder()
    index, length = 0, len(text)
    while True:
        while index < length and text[index] in " \t\r\n":
            index += 1
        if index >= length:
            break
        try:
            value, index = decoder.raw_decode(text, index)
        except ValueError:
            break
        if isinstance(value, (dict, list)):
            docs.append(value)
    return docs


def _reference(row: dict) -> dict | None:
    """`{path, title?, section?}` from one hit row, or None when it names no note."""
    path = row.get("path")
    if not isinstance(path, str) or not path.strip():
        return None
    ref: dict = {"path": path.strip()}
    for key in ("title", "section"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            ref[key] = value.strip()
    return ref


def extract_references(tool: str, arguments: dict, text: str) -> list[dict]:
    """The note references one settled receipt carries, deduped by path, first hit wins.

    `read` names its note through its `path` argument and nothing else. The other tools report
    rows: a `search` / `query_notes` receipt is a sequence of hit documents, a `recall` receipt
    is one document whose `results` mix memory rows (no path, skipped) and note rows, and an
    `outline` is a single document about one note.
    """
    if reference_tool_of(tool) != "read":
        rows: list = []
        for doc in _json_docs(text):
            if isinstance(doc, dict):
                results = doc.get("results")
                rows.extend(results if isinstance(results, list) else [doc])
            elif isinstance(doc, list):
                rows.extend(doc)
        found: list[dict] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            ref = _reference(row)
            if ref is not None and ref["path"] not in seen:
                seen.add(ref["path"])
                found.append(ref)
        return found

    path = arguments.get("path") if isinstance(arguments, dict) else None
    ref = _reference({"path": path})
    return [ref] if ref is not None else []
