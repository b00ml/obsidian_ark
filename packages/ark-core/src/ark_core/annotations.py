"""Per-note annotations: one versioned JSON file per note under the managed area.

A review remark belongs to a note but must never enter the note. ADR 0005 puts each note's
annotations in `<vault>/ark/annotations/<path_sha256[:16]>.json`, keyed by the note's normalized
vault-relative POSIX path: the Markdown file stays byte-identical, the derived index and the link
graph never walk into `ark/`, and two notes never share a file, so review work on note B cannot
disturb note A.

This module owns the storage half only — the envelope, ids, timestamps, validation, the line
range an anchor currently points at, the three edits a reviewer makes (text, intent, settled),
and the canonical Markdown review sheet. Writing files here is a workspace write: the human
UI's edits must not manufacture Git commits (ADR 0005), so nothing in this module commits.
The relocation rules that survive hand edits, and the reserved-write path the Agent's revision
turn uses, are separate concerns layered on this one.

Envelope, exactly:

    {"version": 1, "note_path": "笔记/长文.md", "annotations": [ {...}, ... ]}

One annotation, exactly:

    {"id", "scope": "selection"|"page", "tag", "status": "open"|"resolved",
     "anchor": {...}|null, "comment", "created_at", "updated_at",
     "resolved_at"?, "resolved_commit"?, "agent_note"?}

An annotation's file is deleted when its last annotation is removed: an empty shell under
`ark/annotations/` is noise, not a record.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import string
from datetime import datetime
from pathlib import Path
from typing import Any

VERSION = 1
ANNOTATIONS_DIR = "ark/annotations"
SCOPES = ("selection", "page")
TAGS = ("delete", "rewrite", "expand", "verify", "idea")
STATUSES = ("open", "resolved")

#: What `删减` means when the user clicked it without typing: one click has to be enough.
DELETE_DEFAULT_COMMENT = "删除选中片段并理顺上下文衔接"

#: The fields a stored annotation always carries, in this order.
FIELD_ORDER = ("id", "scope", "tag", "status", "anchor", "comment", "created_at", "updated_at")
OPTIONAL_FIELDS = ("resolved_at", "resolved_commit", "agent_note")
#: The fields an anchor carries; `exact` is the passage, 32 characters of each side disambiguate.
ANCHOR_FIELDS = ("exact", "prefix", "suffix", "heading", "line_hint", "base_hash")
CONTEXT_CHARS = 32

#: The five intents as a reader of an exported review sheet needs to see them. The stored value
#: is the wire vocabulary (`delete`…); this is the one place the human words live, because the
#: export template is text a person pastes into another AI — it cannot be assembled elsewhere.
TAG_LABELS = {
    "delete": "删减",
    "rewrite": "改文案",
    "expand": "补充",
    "verify": "查证",
    "idea": "想法",
}

ID_ALPHABET = string.ascii_lowercase + string.digits


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def normalize_note_path(path: str) -> str:
    """The one spelling a note path has: POSIX separators, no leading `./`, no stray slashes.

    Obsidian on Windows reports `笔记\\长文.md` where the vault stores `笔记/长文.md`; both must
    hash to the same file, or a note would collect two annotation files and lose half its review.
    """
    rel = str(path).strip().replace("\\", "/")
    while rel.startswith("./"):
        rel = rel[2:]
    rel = re.sub(r"/{2,}", "/", rel).strip("/")
    if not rel:
        raise ValueError("note path is empty")
    return rel


def annotation_rel(note_path: str) -> str:
    """Where one note's annotations live, vault-relative: `ark/annotations/<hash>.json`."""
    digest = hashlib.sha256(normalize_note_path(note_path).encode("utf-8")).hexdigest()
    return f"{ANNOTATIONS_DIR}/{digest[:16]}.json"


def path_of(vault: Path, note_path: str) -> Path:
    return vault / annotation_rel(note_path)


def empty(note_path: str) -> dict[str, Any]:
    return {"version": VERSION, "note_path": normalize_note_path(note_path), "annotations": []}


def load(vault: Path, note_path: str) -> dict[str, Any]:
    """The note's annotation envelope; a note that has none reads as an empty one, not an error.

    A file that is not readable as an envelope raises instead of reading as empty: answering
    "you have no annotations" for a file that holds some would let the next write drop them.
    """
    target = path_of(vault, note_path)
    if not target.is_file():
        return empty(note_path)
    try:
        stored = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"annotation file is unreadable: {annotation_rel(note_path)}: {e}") from e
    if not isinstance(stored, dict) or not isinstance(stored.get("annotations"), list):
        raise ValueError(f"annotation file is not an annotation envelope: {annotation_rel(note_path)}")
    return {
        "version": int(stored.get("version", VERSION)),
        "note_path": normalize_note_path(stored.get("note_path") or note_path),
        "annotations": [a for a in stored["annotations"] if isinstance(a, dict)],
    }


def save(vault: Path, note_path: str, annotations: list[dict[str, Any]]) -> None:
    """Write the note's envelope atomically — and delete it when nothing is left to hold."""
    rel = annotation_rel(note_path)
    target = vault / rel
    if not annotations:
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": VERSION, "note_path": normalize_note_path(note_path), "annotations": annotations}
    scratch = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
    scratch.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(scratch, target)


def new_id(vault: Path, note_path: str) -> str:
    """A fresh annotation id, unique inside its note's file. Callers never choose one."""
    taken = {a.get("id") for a in load(vault, note_path)["annotations"]}
    while True:
        candidate = f"a-{datetime.now():%Y%m%d}-{''.join(secrets.choice(ID_ALPHABET) for _ in range(6))}"
        if candidate not in taken:
            return candidate


def _check_choice(value: Any, allowed: tuple[str, ...], what: str) -> str:
    if value not in allowed:
        raise ValueError(f"{what} must be one of {', '.join(allowed)}, got {value!r}")
    return str(value)


class AnnotationNotFound(LookupError):
    """No annotation with that id lives in this note's file.

    `LookupError` rather than `ValueError`: an unknown id is a 404 for whoever asked, while a
    body that violates a rule is a 422 — the HTTP layer maps the two classes differently.
    """


def normalize_anchor(anchor: Any) -> dict[str, Any] | None:
    """The anchor as stored: exactly the six documented fields, or a refusal.

    A selection anchor without its passage cannot be relocated later, so an empty `exact` is
    refused rather than stored as a highlight nobody can ever place again.
    """
    if anchor is None:
        return None
    if not isinstance(anchor, dict):
        raise ValueError("anchor must be an object or null")
    exact = anchor.get("exact")
    if not isinstance(exact, str) or not exact.strip():
        raise ValueError("anchor.exact must not be empty: it is the passage the annotation points at")
    hint = anchor.get("line_hint")
    if not (isinstance(hint, (list, tuple)) and len(hint) == 2 and all(isinstance(n, int) and not isinstance(n, bool) for n in hint)):
        raise ValueError("anchor.line_hint must be two line numbers")
    if not 1 <= hint[0] <= hint[1]:
        raise ValueError("anchor.line_hint must satisfy 1 <= start <= end")
    heading = anchor.get("heading")
    if heading is not None and not isinstance(heading, str):
        raise ValueError("anchor.heading must be text or null")
    clean: dict[str, Any] = {
        "exact": exact,
        "prefix": str(anchor.get("prefix") or ""),
        "suffix": str(anchor.get("suffix") or ""),
        "heading": heading or None,
        "line_hint": [int(hint[0]), int(hint[1])],
        "base_hash": str(anchor.get("base_hash") or ""),
    }
    return clean


def create(
    vault: Path,
    note_path: str,
    *,
    scope: str,
    tag: str,
    anchor: Any = None,
    comment: str | None = None,
) -> dict[str, Any]:
    """Store one new annotation and return it as written.

    `删除` is a one-click intent: choosing it without typing a comment stores the canonical
    instruction instead of refusing, so pruning a sentence never costs a keystroke.
    """
    rel = normalize_note_path(note_path)
    scope = _check_choice(scope, SCOPES, "scope")
    tag = _check_choice(tag, TAGS, "tag")
    if scope == "selection" and anchor is None:
        raise ValueError("a selection annotation needs an anchor: it points at a passage")
    if scope == "page" and anchor is not None:
        raise ValueError("a page annotation carries no anchor: it is about the whole note")
    clean_anchor = normalize_anchor(anchor)
    text = (comment or "").strip()
    if not text:
        if tag != "delete":
            raise ValueError("comment must not be empty")
        text = DELETE_DEFAULT_COMMENT

    envelope = load(vault, rel)
    now = _now()
    annotation = {
        "id": new_id(vault, rel),
        "scope": scope,
        "tag": tag,
        "status": "open",
        "anchor": clean_anchor,
        "comment": text,
        "created_at": now,
        "updated_at": now,
    }
    save(vault, rel, [*envelope["annotations"], annotation])
    return annotation


# ------------------------------------------------------------------ editing


def _index_of(entries: list[dict[str, Any]], annotation_id: str) -> int:
    for index, entry in enumerate(entries):
        if entry.get("id") == annotation_id:
            return index
    raise AnnotationNotFound(f"no annotation {annotation_id!r} in this note")


def update(
    vault: Path,
    note_path: str,
    annotation_id: str,
    *,
    comment: str | None = None,
    tag: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """Edit one stored annotation in place and return it as written.

    Only the three things a reviewer changes are accepted — the words, the intent, and whether it
    is settled. `anchor` is deliberately not here: it is what the editor captured, so it is
    replaced by a real re-anchoring flow rather than typed over by an HTTP body.

    Passing `status="resolved"` stamps `resolved_at` (once — reopening and resolving again moves
    it forward, which is what "when was this settled" means); reopening drops both `resolved_at`
    and `resolved_commit`, because a reopened remark is waiting again and a stale commit short
    hash beside it would claim an edit that no longer answers it.
    """
    rel = normalize_note_path(note_path)
    envelope = load(vault, rel)
    entries = envelope["annotations"]
    index = _index_of(entries, annotation_id)
    current = entries[index]

    changed = False
    if comment is not None:
        text = comment.strip()
        if not text:
            raise ValueError("comment must not be empty")
        if text != current.get("comment"):
            current["comment"] = text
            changed = True
    if tag is not None:
        clean_tag = _check_choice(tag, TAGS, "tag")
        if clean_tag != current.get("tag"):
            current["tag"] = clean_tag
            changed = True
    if status is not None:
        clean_status = _check_choice(status, STATUSES, "status")
        if clean_status != current.get("status"):
            current["status"] = clean_status
            if clean_status == "resolved":
                current["resolved_at"] = _now()
            else:
                current.pop("resolved_at", None)
                current.pop("resolved_commit", None)
            changed = True

    if changed:
        current["updated_at"] = _now()
        entries[index] = current
        save(vault, rel, entries)
    return current


def remove(vault: Path, note_path: str, annotation_id: str) -> None:
    """Drop one annotation; the file itself goes when it was the last one.

    Removing the last remark deletes `ark/annotations/<hash>.json` — `save` owns that rule, so
    every caller (this one, `clear_resolved`, the Agent's resolution path) inherits it and no
    empty shell can be left behind by a caller that forgot.
    """
    rel = normalize_note_path(note_path)
    entries = load(vault, rel)["annotations"]
    index = _index_of(entries, annotation_id)
    del entries[index]
    save(vault, rel, entries)


def clear_resolved(vault: Path, note_path: str) -> int:
    """Drop every settled remark on one note; returns how many went.

    The count is the answer, not a bool: "cleaned 7" and "there was nothing to clean" are
    different outcomes and the panel says so.
    """
    rel = normalize_note_path(note_path)
    entries = load(vault, rel)["annotations"]
    kept = [entry for entry in entries if entry.get("status") != "resolved"]
    removed = len(entries) - len(kept)
    if removed:
        save(vault, rel, kept)
    return removed


# ------------------------------------------------------------------ export


def _quote(annotation: dict[str, Any], heading: str | None) -> str:
    """The `（位于：… · 约第 N 行）` suffix of one exported entry."""
    parts: list[str] = []
    if heading:
        parts.append(f"位于：`{heading}`")
    anchor = annotation.get("anchor")
    hint = anchor.get("line_hint") if isinstance(anchor, dict) else None
    if isinstance(hint, (list, tuple)) and len(hint) == 2:
        start, end = int(hint[0]), int(hint[1])
        parts.append(f"约第 {start} 行" if start == end else f"约第 {start}–{end} 行")
    return f"（{' · '.join(parts)}）" if parts else ""


def export_markdown(
    note_path: str,
    annotations: list[dict[str, Any]],
    *,
    status: str = "open",
) -> str:
    """The canonical review sheet: what `复制` puts on the clipboard, built in one place.

    A single template so a host cannot invent a second dialect of the same instructions: the
    backend answers `GET /v1/annotations/export` with exactly this text, and the panel only
    copies what it was handed.

    Numbering is by the caller's order and nothing else, so re-running an export over an
    unchanged note produces byte-identical text. The heading line states the count, because the
    reader is an external AI that has to know how many items it is being asked to act on.
    """
    label = {
        "open": "未解决",
        "resolved": "已解决",
        "all": "全部",
    }.get(status, status)
    head = f"请根据以下审稿批注修改文档 `{normalize_note_path(note_path)}`（共 {len(annotations)} 条{label}）："
    if not annotations:
        return f"{head}\n\n（这篇笔记没有需要处理的批注。）\n"

    blocks: list[str] = []
    for index, annotation in enumerate(annotations, start=1):
        tag = str(annotation.get("tag") or "idea")
        tag_label = TAG_LABELS.get(tag, tag)
        anchor = annotation.get("anchor") if isinstance(annotation.get("anchor"), dict) else None
        heading = anchor.get("heading") if anchor else None
        lines = [
            f"{index}. **[{tag_label}]**{_quote(annotation, heading if isinstance(heading, str) else None)}"
        ]
        exact = (anchor or {}).get("exact")
        # A page remark points at no passage, so it quotes none: an empty 「」 would read as a
        # passage that failed to load rather than as a remark about the whole note.
        if isinstance(exact, str) and exact.strip():
            lines.append(f"   > 原文：「{exact}」")
        lines.append(f"   - 批注：{annotation.get('comment', '')}")
        blocks.append("\n".join(lines))
    return head + "\n\n" + "\n\n".join(blocks) + "\n"


# ------------------------------------------------------------------ anchoring


def _line_starts(text: str) -> list[int]:
    """The character offset at which each 1-based line starts, plus the end offset."""
    starts, at = [0], 0
    for line in text.splitlines(keepends=True):
        at += len(line)
        starts.append(at)
    return starts


def _line_of(starts: list[int], offset: int) -> int:
    """The 1-based line that `offset` falls on."""
    line = 1
    for index, start in enumerate(starts):
        if start > offset:
            break
        line = index + 1
    return line


def locate(text: str, anchor: Any) -> tuple[int, int] | None:
    """The (start, end) character offsets the anchor's passage occupies now, or None.

    Ticket 03 owns the elastic part (prefix/suffix disambiguation, heading fallback, `drifted`);
    this is the exact-match step every richer rule starts from.
    """
    if not isinstance(anchor, dict):
        return None
    exact = anchor.get("exact")
    if not isinstance(exact, str) or not exact:
        return None
    at = text.find(exact)
    if at < 0:
        return None
    return at, at + len(exact)


def line_range(text: str, anchor: Any) -> list[int] | None:
    """The 1-based inclusive lines the anchor's passage covers in `text`, or None."""
    found = locate(text, anchor)
    if found is None:
        return None
    starts = _line_starts(text)
    start, end = found
    return [_line_of(starts, start), _line_of(starts, max(start, end - 1))]
