"""Per-note annotations: one versioned JSON file per note under the managed area.

A review remark belongs to a note but must never enter the note. ADR 0005 puts each note's
annotations in `<vault>/ark/annotations/<path_sha256[:16]>.json`, keyed by the note's normalized
vault-relative POSIX path: the Markdown file stays byte-identical, the derived index and the link
graph never walk into `ark/`, and two notes never share a file, so review work on note B cannot
disturb note A.

This module owns the storage half — the envelope, ids, timestamps, validation, the three edits a
reviewer makes (text, intent, settled), the canonical Markdown review sheet, and the elastic
anchoring that keeps a remark on its sentence after the note is hand-edited. Writing files here
is a workspace write: the human UI's edits must not manufacture Git commits (ADR 0005), so
nothing in this module commits. The reserved-write path the Agent's revision turn uses is a
separate concern layered on this one.

Anchoring is deliberately a pure function of (note text, anchor): the caller supplies the bytes
as they are now, and gets back the range they map to, whether that is the passage itself or a
fallback the caller must label as drifted.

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
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from ark_core import editing
from ark_core.history import content_hash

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


def write_envelope(vault: Path, rel: str, payload: dict[str, Any]) -> None:
    """Write one envelope to `rel` atomically: a reader never sees a half-written file."""
    target = vault / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    scratch = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
    scratch.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(scratch, target)


def save(vault: Path, note_path: str, annotations: list[dict[str, Any]]) -> None:
    """Write the note's envelope atomically — and delete it when nothing is left to hold."""
    target = path_of(vault, note_path)
    if not annotations:
        target.unlink(missing_ok=True)
        return
    payload = {"version": VERSION, "note_path": normalize_note_path(note_path), "annotations": annotations}
    write_envelope(vault, annotation_rel(note_path), payload)


def new_id(vault: Path, note_path: str) -> str:
    """A fresh annotation id, unique inside its note's file. Callers never choose one."""
    taken = {a.get("id") for a in load(vault, note_path)["annotations"]}
    while True:
        candidate = f"a-{datetime.now():%Y%m%d}-{''.join(secrets.choice(ID_ALPHABET) for _ in range(6))}"
        if candidate not in taken:
            return candidate


# ------------------------------------------------------------------------ migration


@dataclass(frozen=True)
class Migration:
    """What renaming one note path does to the annotations filed under it.

    Computed before any byte moves, so the same plan can be (a) applied as a plain workspace
    write by the host's rename hook and (b) folded into `move`'s single committed file set.
    `payload` is the envelope as it will be stored at `dst_rel`; None means the note had no
    annotations worth keeping, so there is nothing to write and nothing to delete.
    """

    src_rel: str | None
    dst_rel: str
    payload: dict[str, Any] | None

    @property
    def touched(self) -> list[str]:
        """The vault-relative files this migration changes: the old one, then the new one."""
        if self.payload is None or self.src_rel is None:
            return []
        return [self.src_rel, self.dst_rel]

    def apply(self, vault: Path) -> None:
        """Move the annotations: write the new envelope, then drop the old file.

        Written before deleted on purpose — a failure between the two leaves the annotations
        readable under the new path, which is recoverable; the reverse would lose them.
        """
        if self.payload is None or self.src_rel is None:
            return
        write_envelope(vault, self.dst_rel, self.payload)
        (vault / self.src_rel).unlink(missing_ok=True)


def plan_migration(vault: Path, from_path: str, to_path: str) -> Migration:
    """What renaming `from_path` to `to_path` does to that note's annotations.

    A rename is not a copy: the review record belongs to the note, so it follows the note. The
    envelope's own `note_path` is rewritten with it — a file whose header still named the old
    path would be invisible to every later read and would resurrect itself on the next move.
    """
    src_note = normalize_note_path(from_path)
    dst_note = normalize_note_path(to_path)
    if src_note == dst_note:
        raise ValueError("from_path and to_path name the same note")
    src_rel = annotation_rel(src_note)
    dst_rel = annotation_rel(dst_note)
    if not (vault / src_rel).is_file():
        return Migration(None, dst_rel, None)
    if (vault / dst_rel).is_file():
        # Two notes' review records must never merge: the destination already has its own.
        raise ValueError(f"annotations already exist for {dst_note}")
    stored = load(vault, src_note)
    if not stored["annotations"]:
        return Migration(src_rel, dst_rel, None)
    return Migration(
        src_rel,
        dst_rel,
        {"version": VERSION, "note_path": dst_note, "annotations": stored["annotations"]},
    )


def migrate(vault: Path, from_path: str, to_path: str) -> Migration:
    """Rename a note's annotations to the note's new path, as a plain workspace write.

    This is the host-facing entry (`vault.on('rename')` → `POST /v1/annotations/migrate`): it
    commits nothing, because a human renaming a file in Obsidian's tree is not an Ark operation
    (ADR 0005). `move` does not go through here — it folds the same plan into its own commit.
    """
    plan = plan_migration(vault, from_path, to_path)
    plan.apply(vault)
    return plan


@dataclass(frozen=True)
class Removal:
    """What deleting one note does to the annotations filed under it.

    The mirror image of `Migration`: a note that goes away takes its review record with it, and
    because the record is a file of its own it is dropped by a *file deletion* the next commit
    records. Computed before anything is touched, so `delete` can fold the path into its single
    committed file set and one undo restores the note and its remarks together.
    """

    src_rel: str | None

    @property
    def touched(self) -> list[str]:
        """The vault-relative files this removal drops: the annotation file, when one exists."""
        return [self.src_rel] if self.src_rel is not None else []

    def apply(self, vault: Path) -> None:
        if self.src_rel is not None:
            (vault / self.src_rel).unlink(missing_ok=True)


def plan_removal(vault: Path, note_path: str) -> Removal:
    """What deleting `note_path` does to that note's annotations: drops them with it.

    Unlike a move this can never conflict: a note has at most one record, and a record left
    behind by an earlier deletion of the same path is still that note's own — dropping it is the
    same act. Nothing is read from the file, so a corrupt record cannot block a deletion.
    """
    rel = annotation_rel(note_path)
    return Removal(rel if (vault / rel).is_file() else None)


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
    if clean_anchor is not None and not clean_anchor.get("base_hash"):
        # Stamp the note's hash at capture time on the server, never trusting a caller to send
        # it: the anchor's fast path (rule 1 in `locate`) compares this against the current
        # bytes, so a blank value would silently cost every annotation that fast path.
        clean_anchor["base_hash"] = content_hash(vault, rel)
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


def set_states(
    vault: Path,
    note_path: str,
    resolutions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Settle or keep several remarks in one write; answer with what changed and what was skipped.

    This is the Agent's batch close-out: one revise turn resolves the remarks it applied and keeps
    the ones it could not, writing the reason into `agent_note`. One envelope write for the whole
    batch is what lets the caller put the annotation file into a single commit beside the note.

    A resolution names an id and the status it should end in. `agent_note` is optional text for a
    kept item ("查证不到出处，先保留"), and an explicitly blank one clears a stale note rather than
    storing whitespace. An unknown id is reported in `skipped` and never raises: a remark may have
    been deleted between the read and this write, and failing the batch would then also refuse the
    remarks that are still there. Nothing is dropped from the file either way — only a status and a
    note change.
    """
    rel = normalize_note_path(note_path)
    entries = load(vault, rel)["annotations"]
    by_id = {entry.get("id"): entry for entry in entries}
    updated: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    changed = False
    now = _now()

    for resolution in resolutions:
        if not isinstance(resolution, dict):
            skipped.append({"id": "", "reason": "a resolution must be an object"})
            continue
        annotation_id = resolution.get("id")
        entry = by_id.get(annotation_id) if isinstance(annotation_id, str) else None
        if entry is None:
            skipped.append(
                {"id": str(annotation_id or ""), "reason": "no annotation with that id in this note"}
            )
            continue
        status = resolution.get("status")
        if status not in STATUSES:
            skipped.append(
                {
                    "id": str(annotation_id),
                    "reason": f"status must be one of {', '.join(STATUSES)}, got {status!r}",
                }
            )
            continue
        if "agent_note" in resolution:
            note = resolution.get("agent_note")
            if note is not None and not isinstance(note, str):
                skipped.append({"id": str(annotation_id), "reason": "agent_note must be text or null"})
                continue
            text = (note or "").strip()
            if entry.get("agent_note") != (text or None):
                if text:
                    entry["agent_note"] = text
                else:
                    entry.pop("agent_note", None)
                changed = True
        if entry.get("status") != status:
            entry["status"] = status
            if status == "resolved":
                entry["resolved_at"] = now
            else:
                entry.pop("resolved_at", None)
                entry.pop("resolved_commit", None)
            changed = True
        entry["updated_at"] = now
        updated.append(dict(entry))

    if changed:
        save(vault, rel, entries)
    return {
        "note_path": rel,
        "updated": updated,
        "skipped": skipped,
        "open_remaining": sum(1 for entry in entries if entry.get("status") == "open"),
    }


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

#: A section match is worth half of a perfect two-sided context match: the user's own words
#: either side of the passage are the strongest evidence, the surrounding section the next,
#: and the remembered line only breaks ties. One scale, so the ranking stays explainable.
CONTEXT_WEIGHT = 2
SECTION_WEIGHT = CONTEXT_CHARS * CONTEXT_WEIGHT
#: How far a line may drift before the distance term stops growing: a passage that moved
#: across the whole note is not *more* wrong than one that moved 32 lines.
DISTANCE_CAP = CONTEXT_CHARS


class Placement(NamedTuple):
    """Where an anchor lands in the note as it is now.

    `drifted` is the one fact the panel and the revision turn both need: it means the passage
    itself is no longer in the note, so the range below points at its section (or the top of
    the document) and must never be drawn as a highlight over the user's text.
    """

    start_line: int
    end_line: int
    drifted: bool


def _hash(text: str) -> str:
    """The content hash an anchor's `base_hash` is compared against.

    Same definition as `history.content_hash` (SHA-256 of the note's raw bytes), so an anchor
    stamped by `create()` matches what `locate()` recomputes from the file. If the two used
    different definitions, anchoring rule 1 — the fast path — would never fire in production.
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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


def _span(text: str, starts: list[int], start: int, end: int) -> tuple[int, int]:
    """The 1-based line range a character span covers; the last character decides the end."""
    return _line_of(starts, start), _line_of(starts, max(start, end - 1))


def _occurrences(text: str, exact: str) -> list[int]:
    """Every character offset where `exact` starts. Overlapping occurrences all count."""
    found: list[int] = []
    at = text.find(exact)
    while at >= 0:
        found.append(at)
        at = text.find(exact, at + 1)
    return found


def _heading_title(raw: Any) -> str | None:
    """A section title in the one spelling comparisons use: no `#` level, no stray space.

    The editor stores what it parsed (`小节`); a hand-written anchor may carry `## 小节`. Both
    name the same section, so the comparison normalizes instead of silently never matching.
    """
    if not isinstance(raw, str):
        return None
    title = raw.strip().lstrip("#").strip()
    return title or None


def _headings(text: str) -> list[tuple[int, int, str]]:
    """(0-based line index, level, title) of every ATX heading outside code fences.

    The same parser `outline` and `patch` navigate by (`ark_core.editing._headings`), so a
    fenced `#` line is quoted code here exactly as it is there — an annotation can never be
    relocated under a section heading that is itself inside a code block.
    """
    return editing._headings(text.splitlines(keepends=True))


def _section_at(headings: list[tuple[int, int, str]], line: int) -> str | None:
    """The title of the last heading at or above 1-based `line`; None above the first heading."""
    nearest = None
    for index, _level, title in headings:
        if index + 1 > line:
            break  # headings are in document order, so every later one is below the line
        nearest = title
    return nearest


def _hint(anchor: dict[str, Any]) -> tuple[int, int]:
    """The remembered 1-based line range, or the document start when it is missing."""
    hint = anchor.get("line_hint")
    if (
        isinstance(hint, (list, tuple))
        and len(hint) == 2
        and all(isinstance(n, int) and not isinstance(n, bool) for n in hint)
        and 1 <= hint[0] <= hint[1]
    ):
        return hint[0], hint[1]
    return 1, 1


def _shared_before(text: str, at: int, prefix: str) -> int:
    """How many characters of `prefix` — the text just before the passage then — still precede it."""
    limit = min(len(prefix), at, CONTEXT_CHARS)
    shared = 0
    while shared < limit and prefix[-1 - shared] == text[at - 1 - shared]:
        shared += 1
    return shared


def _shared_after(text: str, at: int, suffix: str) -> int:
    """How many characters of `suffix` — the text just after the passage then — still follow it."""
    limit = min(len(suffix), len(text) - at, CONTEXT_CHARS)
    shared = 0
    while shared < limit and suffix[shared] == text[at + shared]:
        shared += 1
    return shared


def _evidence(
    text: str,
    at: int,
    exact: str,
    anchor: dict[str, Any],
    starts: list[int],
    headings: list[tuple[int, int, str]],
    hint: tuple[int, int],
) -> tuple[int, int]:
    """(score, line distance) for one candidate occurrence of `exact`.

    Score is context overlap (`prefix` + `suffix`, at most 64 characters) weight-doubled, plus a
    section match, minus the line distance capped at 32 — so a candidate carrying the user's
    neighbouring words at distance wins over a nearer stranger, and the remembered line settles
    two otherwise identical occurrences.
    """
    context = _shared_before(text, at, str(anchor.get("prefix") or "")) + _shared_after(
        text, at + len(exact), str(anchor.get("suffix") or "")
    )
    wanted = _heading_title(anchor.get("heading"))
    line = _line_of(starts, at)
    section = _section_at(headings, line)
    same_section = wanted is not None and _heading_title(section) == wanted
    distance = abs(line - hint[0])
    score = (
        CONTEXT_WEIGHT * context
        + (SECTION_WEIGHT if same_section else 0)
        - min(distance, DISTANCE_CAP)
    )
    return score, distance


def locate(text: str, anchor: Any, *, current_hash: str | None = None) -> Placement | None:
    """Where the anchor's passage sits in `text` now — or the section it fell back to.

    The rules, in the order they are tried, are the four facts in one anchor paying for each
    other's failure:

    1. `base_hash` still matches: the note is byte-for-byte what it was, so `line_hint` *is* the
       answer. Verifying `exact` at the hint keeps a corrupt hint from becoming a wrong range.
    2. Otherwise the passage is looked up. One occurrence is the answer wherever it moved to.
       Several are disambiguated by `prefix`/`suffix` overlap, the matching `heading`, and the
       distance from `line_hint` — never by "first one wins", which is how a highlight ends up
       on an unrelated paragraph.
    3. Zero occurrences: the passage is gone. The range degrades to its section's heading line,
       or to the first line when even that heading is gone, and `drifted` says so. A drifted
       range is a place to read from, never a claim about the user's text.

    `current_hash` is the note's hash as the caller computed it (the HTTP response already
    reports one); when omitted, the hash of `text` is used.
    """
    if not isinstance(anchor, dict):
        return None
    exact = anchor.get("exact")
    if not isinstance(exact, str) or not exact:
        return None
    starts = _line_starts(text)
    hint = _hint(anchor)
    headings = _headings(text)

    base_hash = str(anchor.get("base_hash") or "")
    if base_hash and base_hash == (current_hash or _hash(text)):
        # Unchanged note: the remembered range only has to be confirmed, not searched.
        low, high = starts[hint[0] - 1], starts[min(hint[1], len(starts) - 1)]
        at = text.find(exact, low, high)
        if at >= 0 and at + len(exact) <= high:
            start, end = _span(text, starts, at, at + len(exact))
            return Placement(start, end, False)

    candidates = _occurrences(text, exact)
    if candidates:
        # Score every candidate once, then take the best: highest evidence, then the nearest
        # remembered line, then the earliest occurrence so an exact tie is still deterministic.
        scored = [
            (*_evidence(text, at, exact, anchor, starts, headings, hint), at) for at in candidates
        ]
        _score, _distance, best = min(scored, key=lambda row: (-row[0], row[1], row[2]))
        start, end = _span(text, starts, best, best + len(exact))
        return Placement(start, end, False)

    wanted = _heading_title(anchor.get("heading"))
    if wanted is not None:
        near = [index for index, _level, title in headings if _heading_title(title) == wanted]
        if near:
            line = min((index + 1 for index in near), key=lambda n: (abs(n - hint[0]), n))
            return Placement(line, line, True)
    return Placement(1, 1, True)


# ------------------------------------------------------------------ description

#: The fields every annotation answer carries, in this order: the stored ones first, then the
#: three facts computed against the note as it is now. One list, because `GET /v1/annotations` and
#: the Agent's own `ark_annotations_list` must answer the same shape — a second order would let a
#: host and the revising model disagree about which item they are looking at.
DESCRIBED_FIELDS = (
    "id",
    "note_path",
    "scope",
    "tag",
    "status",
    "anchor",
    "comment",
    "created_at",
    "updated_at",
)


def describe_entry(
    entry: dict[str, Any],
    note_path: str,
    text: str | None,
    current_hash: str | None = None,
) -> dict[str, Any]:
    """One stored annotation plus the facts that depend on the note as it is right now.

    `line_range` and `drifted` are the elastic anchor's answer, computed here because only the
    server holds the note: a drifted remark still gets a range — its section's heading, or the top
    of the document — so a caller always has somewhere to look, and `drifted` is what says the
    passage itself is gone.
    """
    described: dict[str, Any] = {
        "id": entry.get("id", ""),
        "note_path": note_path,
        "scope": entry.get("scope", "page"),
        "tag": entry.get("tag", "idea"),
        "status": entry.get("status", "open"),
        "anchor": entry.get("anchor"),
        "comment": entry.get("comment", ""),
        "created_at": entry.get("created_at", ""),
        "updated_at": entry.get("updated_at", ""),
    }
    for optional in OPTIONAL_FIELDS:
        if entry.get(optional) is not None:
            described[optional] = entry[optional]
    placed = locate(text, described["anchor"], current_hash=current_hash) if text is not None else None
    described["line_range"] = [placed.start_line, placed.end_line] if placed is not None else None
    described["drifted"] = placed.drifted if placed is not None else False
    return described


def describe_order(item: dict[str, Any]) -> tuple:
    """Where a remark sits in its note: first the passage, then creation order.

    A page remark has no position, so it sorts before the passages it is about — the whole-note
    instruction reads first, then the line-by-line ones, which is how the export numbers them too.
    """
    return (item["line_range"][0] if item["line_range"] else -1, item["created_at"])


def describe_note(vault: Path, note_path: str, *, status: str = "open") -> list[dict[str, Any]]:
    """One note's remarks, in note order, narrowed to `status` and placed against the note now.

    The one reader both the HTTP route and the Agent's `ark_annotations_list` call, so the panel
    and the revising model are never looking at two different orders or two different ranges.
    """
    rel = normalize_note_path(note_path)
    entries = load(vault, rel)["annotations"]
    selected = entries if status == "all" else [e for e in entries if e.get("status", "open") == status]
    if not selected:
        return []
    text = _note_text_of(vault, rel)
    # One hash per note, not per annotation: relocation compares against the same bytes each time.
    note_hash = content_hash(vault, rel) if text is not None else None
    items = [describe_entry(entry, rel, text, note_hash) for entry in selected]
    return sorted(items, key=describe_order)


def _note_text_of(vault: Path, note_path: str) -> str | None:
    """The note's text, or None when it cannot be read (an annotation file may outlive its note)."""
    try:
        return (vault / note_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def line_range(
    text: str, anchor: Any, *, current_hash: str | None = None
) -> list[int] | None:
    """The 1-based inclusive lines the annotation points at now, or None for a page remark.

    A drifted anchor still has a range — its section, or the top of the note — because the panel
    needs somewhere to send `定位`. `drifted` is what tells the two apart, not `None`.
    """
    placed = locate(text, anchor, current_hash=current_hash)
    if placed is None:
        return None
    return [placed.start_line, placed.end_line]
