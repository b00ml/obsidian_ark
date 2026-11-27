"""The projection view: what one model request actually carries.

Three objects stay apart (design §6.1):

- **轮次原貌缓冲** — `Agent.messages`: every message and every raw receipt, in memory only.
- **送模投影视图** — built fresh before each model request. Stale, overlong *read-only* receipts
  become deterministic stubs that keep the anchors a precise re-read needs; `read`'s
  line-navigation header is rendered from the `_meta` Core sent back. The buffer is never rewritten.
- **会话记录 / 运行轨迹** — the session file gets no tool body; the trace records the receipt and,
  in `full`, what the projection actually sent.

Folding costs no model call: a stub is a pure function of the tool name, its arguments, the
receipt's length and Core's `_meta`. A write or a confirmation receipt is never folded — those are
the evidence that something happened, not context that can be re-read.

The single-step cap is separate from folding: a receipt longer than
`agent.max_tool_result_chars` is cut through a structure-aware envelope *when it arrives*, so the
buffer itself never holds an unstructured slice of a JSON array.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

DEFAULT_KEEP_RECENT_STEPS = 3
# Measured on a real 242-note vault (median 5,199 chars, p90 22,360, p99 43,236): at 1,500
# three quarters of the notes fold the moment they go stale, so a turn that still needs one
# gets anchors instead of content. 8,000 keeps the top 40% folding - the genuinely long notes,
# which is what folding is for - and leaves the median note whole.
DEFAULT_FOLD_CHAR_THRESHOLD = 8000
# Same vault: at 10,000 a `read` clips 30% of the notes and the model sees 65% of the text.
# 24,000 clips 8%, and the few notes above it stay reachable because `read` takes a line range
# and `_meta` carries the total - the cut costs one more call, not the content.
DEFAULT_MAX_TOOL_RESULT_CHARS = 24000

# A loaded Skill's body is an operating instruction, not evidence: it must never be folded away.
UNCUT_TOOLS = frozenset({"ark_load_skill"})

STUB_MARK = "[已折叠]"
IDENTITY_KEYS = ("path", "title", "source", "url", "canonical_url", "bvid", "id", "slug", "name", "query")
LIST_KEYS = ("results", "hits", "items", "data", "notes", "matches")
ANCHOR_LIMIT = 6
ARGUMENTS_CHARS = 200


@dataclass(frozen=True)
class Policy:
    """The three numbers that decide how much of the buffer a request carries."""

    keep_recent_steps: int = DEFAULT_KEEP_RECENT_STEPS
    fold_char_threshold: int = DEFAULT_FOLD_CHAR_THRESHOLD
    max_tool_result_chars: int = DEFAULT_MAX_TOOL_RESULT_CHARS


@dataclass
class Origins:
    """Where each tool message came from, so the view can tell stale from recent."""

    turn: dict[str, int] = field(default_factory=dict)
    step: dict[str, int] = field(default_factory=dict)
    tool: dict[str, str] = field(default_factory=dict)
    arguments: dict[str, dict] = field(default_factory=dict)
    meta: dict[str, dict] = field(default_factory=dict)

    def record(self, call_id: str, *, turn: int, step: int, tool: str, arguments: dict, meta: dict | None) -> None:
        self.turn[call_id] = turn
        self.step[call_id] = step
        self.tool[call_id] = tool
        self.arguments[call_id] = dict(arguments or {})
        if isinstance(meta, dict):
            self.meta[call_id] = dict(meta)


# ------------------------------------------------------------------ readable anchors


def navigation(meta: dict | None) -> str | None:
    """The line-navigation header for a `read` receipt, from the `_meta` Core sent back.

    Core keeps `content[0].text` as pure Markdown for every other host; the numbers ride in
    `_meta`, and this is the one place the agent renders them for the model.
    """
    if not isinstance(meta, dict):
        return None
    path, total, shown = meta.get("path"), meta.get("total_lines"), meta.get("shown_range")
    if not isinstance(path, str) or not isinstance(total, int):
        return None
    if total == 0:
        return f"[read {path} 空文件，共 0 行]"
    start, end = 1, total
    if isinstance(shown, (list, tuple)) and len(shown) == 2 and all(isinstance(n, int) for n in shown):
        start, end = shown
    return f"[read {path} 第 {start}–{end} 行 / 共 {total} 行]"


def _cap(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _identity(item) -> str | None:
    """The one field that names a JSON item, so a stub can say *which* hits were there."""
    if isinstance(item, str):
        return _cap(item, 80)
    if not isinstance(item, dict):
        return None
    for key in IDENTITY_KEYS:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return _cap(value.strip(), 80)
    return None


def _json_anchors(text: str) -> list[str]:
    """Deterministic anchors from a JSON receipt: how many items, and which ones."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        # A list-returning tool answers one content item per element, so the receipt is a row of
        # JSON documents rather than one array. Its anchors are exactly what a stub needs most:
        # the query's hit paths.
        sequence = _json_sequence(text)
        return [] if sequence is None else _list_anchors(sequence)
    if isinstance(data, list):
        return _list_anchors(data)
    if isinstance(data, dict):
        for key in LIST_KEYS:
            if isinstance(data.get(key), list):
                return _list_anchors(data[key], key=key)
        return _object_anchors(data)
    return []


def _list_anchors(items: list, key: str = "") -> list[str]:
    names = [name for name in (_identity(item) for item in items) if name]
    head = f"- 共 {len(items)} 条" + (f"（字段 {key}）" if key else "")
    if names:
        shown = "、".join(names[:ANCHOR_LIMIT])
        more = f" 等 {len(names)} 条" if len(names) > ANCHOR_LIMIT else ""
        head += f"：{shown}{more}"
    return [head]


def _object_anchors(data: dict) -> list[str]:
    anchors = [f"- 字段：{', '.join(list(data)[:ANCHOR_LIMIT])}"]
    for key in IDENTITY_KEYS:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            anchors.append(f"- {key}：{_cap(value.strip(), 120)}")
    for key, value in data.items():
        if isinstance(value, str) and len(value) > 200:
            anchors.append(f"- {key} 原长：{len(value)} 字符")
    return anchors


#: How many heading anchors an `outline` stub keeps: enough to aim a `read(range=...)` at a
#: section, few enough that the tree is not rebuilt. A stub is a pointer, not a second copy.
OUTLINE_ANCHORS = 3


def _outline_anchors(data: dict) -> list[str] | None:
    """The anchors of an `outline` receipt: which note, how long, its hash, and a few sections.

    An outline exists to be navigated, so its stub keeps exactly what a re-read needs and drops
    the tree: `path`, `total_lines`, `content_hash` (the same hash `read` publishes) and the
    first few headings with their line ranges. None when the receipt is not an outline, so the
    generic anchors handle it instead.
    """
    path, total = data.get("path"), data.get("total_lines")
    headings = data.get("headings")
    if not isinstance(path, str) or not isinstance(total, int) or not isinstance(headings, list):
        return None
    anchors = [f"- 大纲：{_cap(path, 120)}，共 {total} 行"]
    digest = data.get("content_hash")
    if isinstance(digest, str) and digest:
        anchors.append(f"- content_hash：{digest[:8]}…（写回执时作 expected_hash）")
    sections = [h for h in headings if isinstance(h, dict) and isinstance(h.get("title"), str)]
    if sections:
        shown = []
        for section in sections[:OUTLINE_ANCHORS]:
            start, end = section.get("start_line"), section.get("end_line")
            if isinstance(start, int) and isinstance(end, int):
                shown.append(f"`{_cap(section['title'], 40)}` [{start}, {end}]")
            else:
                shown.append(f"`{_cap(section['title'], 40)}`")
        more = f" 等共 {len(sections)} 个" if len(sections) > len(shown) else ""
        anchors.append(f"- 标题：{'、'.join(shown)}{more}")
    return anchors


def stub(tool: str, arguments: dict, content: str, meta: dict | None) -> str:
    """The deterministic short receipt that stands in for a folded read-only result."""
    short = tool.rsplit("__", 1)[-1] or tool
    lines = [f"{STUB_MARK} {tool} 的只读回执，原 {len(content)} 字符"]
    header = navigation(meta)
    if header:
        lines.append(f"- 位置：{header.strip('[]')}")
    if arguments:
        rendered = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
        lines.append(f"- 参数：{_cap(rendered, ARGUMENTS_CHARS)}")
    outline_anchors = None
    if short == "outline":
        try:
            parsed = json.loads(content)
        except (json.JSONDecodeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            outline_anchors = _outline_anchors(parsed)
    lines.extend(outline_anchors if outline_anchors is not None else _json_anchors(content))
    retry = "按上面的参数重新调用；read 还可以用 range 只取需要的行段" if short == "read" else "按上面的参数重新调用"
    lines.append(f"需要正文时{retry}。")
    return "\n".join(lines)


# ------------------------------------------------------------------ structure-aware envelope


def envelope(text: str, limit: int) -> tuple[str, bool]:
    """Trim one receipt to `limit` characters without destroying its structure.

    Valid JSON keeps its shape: a list loses whole trailing items, a dict keeps its fields and
    loses items from its main list, and the omission is named in the payload. Plain text keeps its
    head and its closing tail, with the dropped middle counted in lines and characters.
    """
    if limit <= 0 or len(text) <= limit:
        return text, False
    structured = _envelope_json(text, limit)
    if structured is not None:
        return structured, True
    return _envelope_text(text, limit), True


def _json_sequence(text: str) -> list | None:
    """The values of a receipt that is several JSON documents in a row, or None.

    A tool that answers with a Python list (`search`, `history`) reaches the agent as one JSON
    document per content item, which is what a JSON-lines file looks like once the items are
    joined. Trimming it by characters would leave a half-written hit behind.
    """
    decoder = json.JSONDecoder()
    values: list = []
    index, length = 0, len(text)
    while True:
        while index < length and text[index] in " \t\r\n":
            index += 1
        if index >= length:
            break
        try:
            value, index = decoder.raw_decode(text, index)
        except ValueError:
            return None
        values.append(value)
    return values if len(values) > 1 else None


def _envelope_json(text: str, limit: int) -> str | None:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        sequence = _json_sequence(text)
        return None if sequence is None else _trim_list(sequence, limit=limit)
    if isinstance(data, list):
        return _trim_list(data, limit=limit)
    if isinstance(data, dict):
        for key in LIST_KEYS:
            if isinstance(data.get(key), list):
                return _trim_list(data[key], container=data, key=key, limit=limit)
    return None


def _trim_list(items: list, *, container: dict | None = None, key: str = "", limit: int) -> str | None:
    """The longest prefix of `items` that still fits, with the omission named in the payload.

    A bare list keeps its shape and ends in a marker item; a dict keeps every one of its fields
    and only loses trailing items of its main list, so the caller can still read `truncated`,
    `total` and the other scalars a tool reported.
    """
    total = len(items)
    for keep in range(total - 1, -1, -1):
        omitted = {"omitted": total - keep, "total": total}
        if container is None:
            payload: object = [*items[:keep], {"_omitted": omitted}]
        else:
            payload = {**container, key: list(items[:keep]), "_omitted": {**omitted, key: key}}
        rendered = json.dumps(payload, ensure_ascii=False, indent=1)
        if len(rendered) <= limit:
            return rendered
    return None


def _envelope_text(text: str, limit: int) -> str:
    note_room = 90
    room = max(0, limit - note_room)
    head_budget = int(room * 0.68)
    tail_budget = room - head_budget
    head = text[:head_budget]
    tail = text[len(text) - tail_budget :] if tail_budget else ""
    # Cut at line boundaries so the body does not start or end mid-sentence.
    if "\n" in head:
        head = head[: head.rindex("\n") + 1]
    if "\n" in tail:
        tail = tail[tail.index("\n") + 1 :]
    omitted = text[len(head) : len(text) - len(tail)] if tail else text[len(head) :]
    lines = omitted.count("\n")
    note = (
        f"\n……（中间省略 {lines} 行 / {len(omitted)} 字符，尾部收束段已保留；"
        f"需要时用 range 或更精确的查询重读）……\n"
    )
    return f"{head}{note}{tail}"


# ------------------------------------------------------------------ the view itself


def fold(
    messages: list[dict],
    *,
    current_turn: int,
    current_step: int,
    origins: Origins,
    policy: Policy,
    side_effect_of,
) -> tuple[list[dict], dict]:
    """Build the request messages for one step, plus an account of what the projection changed.

    `side_effect_of(tool_name)` answers the trusted side effect (`read` / `vault_write` /
    `external_write`); only `read` receipts are foldable.
    """
    view: list[dict] = []
    entries: list[dict] = []
    folded: list[dict] = []
    navigated: list[dict] = []
    system_chars = 0

    for message in messages:
        copy = dict(message)
        role = copy.get("role")
        if role == "tool":
            call_id = str(copy.get("tool_call_id") or "")
            tool = origins.tool.get(call_id, "")
            content = copy.get("content") or ""
            meta = origins.meta.get(call_id)
            sent = "verbatim"
            if _foldable(call_id, tool, content, origins, policy, current_turn, current_step, side_effect_of):
                copy["content"] = stub(tool, origins.arguments.get(call_id) or {}, content, meta)
                folded.append(
                    {
                        "call_id": call_id,
                        "tool": tool,
                        "original_chars": len(content),
                        "stub": copy["content"],
                    }
                )
                sent = "folded"
            elif (header := navigation(meta)) is not None:
                copy["content"] = f"{header}\n\n{content}"
                navigated.append({"call_id": call_id, "tool": tool, "header": header})
                sent = "navigated"
            view.append(copy)
            entries.append(
                {"role": "tool", "call_id": call_id, "tool": tool, "chars": len(copy["content"]), "sent": sent}
            )
            continue
        if role == "system":
            system_chars += len(str(copy.get("content") or ""))
        view.append(copy)
        entry = {"role": role, "chars": len(str(copy.get("content") or ""))}
        if isinstance(copy.get("tool_calls"), list):
            entry["tool_calls"] = [call.get("function", {}).get("name", "") for call in copy["tool_calls"]]
        entries.append(entry)

    return view, {
        "system_chars": system_chars,
        "messages": entries,
        "folded": folded,
        "navigated": navigated,
    }


def _foldable(
    call_id: str,
    tool: str,
    content: str,
    origins: Origins,
    policy: Policy,
    current_turn: int,
    current_step: int,
    side_effect_of,
) -> bool:
    """A stale, overlong, read-only, non-instruction receipt — and nothing else."""
    if not call_id or not tool or len(content) <= policy.fold_char_threshold:
        return False
    if tool.rsplit("__", 1)[-1] in UNCUT_TOOLS:
        return False
    if side_effect_of(tool) != "read":
        return False
    turn = origins.turn.get(call_id)
    step = origins.step.get(call_id)
    if turn is None or step is None:
        return False
    if turn < current_turn:
        return True
    return current_step - step > policy.keep_recent_steps
