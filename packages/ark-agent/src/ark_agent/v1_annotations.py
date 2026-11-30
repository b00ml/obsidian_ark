"""The `/v1/annotations` routes: the review remarks of one note, or of the vault.

Annotations are a human's review record, so their surface is HTTP only — ADR 0005 keeps them off
the external `/mcp` tool list entirely. Every payload this module puts on the wire is a model from
`ark_agent.contracts`; the storage rules (one versioned file per note under `ark/annotations/`, a
deleted file when nothing is left) live in `ark_core.annotations`.

Three boundaries matter here and are enforced at the route, not left to callers:

- a `path` goes through Core's path guard, so neither `../outside.md` nor Ark's own
  `ark/annotations/…` can be read or written through this API;
- an unknown note is a 404 that names it, never an empty list — "no annotations" and "no such
  note" are different answers, and a host that conflates them offers an action that cannot work;
- nothing here commits. Every write is a workspace write to the managed area, because a human's
  review remarks must not manufacture Git commits (ADR 0005). That includes the migrate route,
  whose one exception upstream is that it must accept a path the host has already renamed.

The export route and the panel's `复制` share one template: `ark_core.annotations.export_markdown`
is the only place that text is assembled, so a host cannot grow a second dialect of it.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException

from ark_agent.contracts import (
    AnnotationClearResolvedRequest,
    AnnotationClearResolvedResponse,
    AnnotationCreateRequest,
    AnnotationDeleteRequest,
    AnnotationDeleteResponse,
    AnnotationExportResponse,
    AnnotationFilter,
    AnnotationItem,
    AnnotationListResponse,
    AnnotationMigrateRequest,
    AnnotationMigrateResponse,
    AnnotationUpdateRequest,
)
from ark_core import annotations
from ark_core.config import Config
from ark_core.history import content_hash
from ark_core.paths import PathGuardError, resolve_in_vault


def _note_rel(config: Config, path: str) -> str:
    """The note's normalized vault-relative path, or the HTTP error the caller deserves."""
    try:
        target = resolve_in_vault(config.vault, path)
    except PathGuardError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"note not found: {path}")
    return target.relative_to(config.vault.resolve()).as_posix()


def _stored_rel(config: Config, path: str) -> str:
    """A path the migrate route records, without requiring either note to exist yet.

    The host renames the file *before* it can tell the server, so `from_path` is normally
    already gone and `to_path` already present; requiring either to exist would make the hook
    unusable. The path guard still applies: this route must never be a way to read or write
    outside the vault, or into Ark's own `ark/` area.
    """
    try:
        target = resolve_in_vault(config.vault, path)
    except PathGuardError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return target.relative_to(config.vault.resolve()).as_posix()


def _note_text(config: Config, note_path: str) -> str | None:
    try:
        return (config.vault / note_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _stored_envelopes(config: Config) -> list[dict[str, Any]]:
    """Every readable annotation file, in a stable order.

    An unreadable file is skipped rather than failing the whole list: one corrupt review record
    must not make the panel useless for every other note. Writing remains the place that refuses.
    """
    found: list[dict[str, Any]] = []
    directory = config.vault / annotations.ANNOTATIONS_DIR
    for file in sorted(directory.glob("*.json")) if directory.is_dir() else []:
        try:
            stored = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(stored, dict) and isinstance(stored.get("annotations"), list):
            found.append(stored)
    return found


def _item(stored: dict, note_path: str, text: str | None, current_hash: str | None = None) -> dict:
    """One stored annotation plus the facts that depend on the note as it is right now.

    `line_range` and `drifted` are the elastic anchor's answer, computed here because only the
    server holds the note: a drifted remark still gets a range — its section's heading, or the
    top of the document — so `定位` always has somewhere to go, and `drifted` is what tells the
    panel not to draw it over the user's text.
    """
    item: dict[str, Any] = {
        "id": stored.get("id", ""),
        "note_path": note_path,
        "scope": stored.get("scope", "page"),
        "tag": stored.get("tag", "idea"),
        "status": stored.get("status", "open"),
        "anchor": stored.get("anchor"),
        "comment": stored.get("comment", ""),
        "created_at": stored.get("created_at", ""),
        "updated_at": stored.get("updated_at", ""),
    }
    for optional in ("resolved_at", "resolved_commit", "agent_note"):
        if stored.get(optional) is not None:
            item[optional] = stored[optional]
    placed = (
        annotations.locate(text, item["anchor"], current_hash=current_hash)
        if text is not None
        else None
    )
    item["line_range"] = [placed.start_line, placed.end_line] if placed is not None else None
    item["drifted"] = placed.drifted if placed is not None else False
    return item


def _item_order(item: dict) -> tuple:
    """Where a remark sits in its note: first the passage, then creation order.

    A page remark has no position, so it sorts before the passages it is about — the whole-note
    instruction reads first, then the line-by-line ones, which is also how the export numbers them.
    """
    return (item["line_range"][0] if item["line_range"] else -1, item["created_at"])


def _items_of(config: Config, note_path: str, status: AnnotationFilter) -> list[dict]:
    """One note's remarks in order, narrowed to `status`, placed against the note as it is now."""
    try:
        stored = annotations.load(config.vault, note_path)["annotations"]
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    text = _note_text(config, note_path)
    # One hash per note, not per annotation: relocation compares against the same bytes each time.
    note_hash = content_hash(config.vault, note_path) if text is not None else None
    items = [_item(entry, note_path, text, note_hash) for entry in stored]
    if status is not AnnotationFilter.ALL:
        items = [item for item in items if item["status"] == status.value]
    return sorted(items, key=_item_order)


def _open_count(config: Config, note_path: str) -> int:
    """How many of this note's remarks still wait — the number a badge shows after a write."""
    try:
        stored = annotations.load(config.vault, note_path)["annotations"]
    except ValueError:
        return 0
    return sum(1 for entry in stored if entry.get("status") == "open")


def _translate(error: ValueError) -> HTTPException:
    """A storage refusal as the status code the caller can act on.

    An unknown id is a 404 (`annotations.AnnotationNotFound` is a `LookupError`, so it never
    reaches here); everything else is a rule the body broke, which is a 422.
    """
    return HTTPException(status_code=422, detail=str(error))


def attach_annotation_routes(router: APIRouter, config: Config) -> None:
    """Add the annotation routes to the shared `/v1` router.

    Registered from `v1.create_router`, so the committed OpenAPI snapshot exports them and a
    later route or field cannot appear on the wire without re-exporting that snapshot.
    """

    @router.get("/annotations", response_model=AnnotationListResponse)
    async def list_annotations(
        path: str | None = None, status: AnnotationFilter = AnnotationFilter.OPEN
    ) -> AnnotationListResponse:
        """The review remarks of one note (`path`) or of the whole vault, filtered by status.

        `status` is `open` (default), `resolved`, or `all`. `open_counts` reports every note in
        scope, whatever `status` filtered, so a tab badge and its filter tallies never disagree.
        """
        note_path = _note_rel(config, path) if path else None
        envelopes = _stored_envelopes(config)
        open_counts: dict[str, int] = {}
        for envelope in envelopes:
            stored_note = str(envelope.get("note_path") or "")
            if not stored_note or (note_path is not None and stored_note != note_path):
                continue
            opened = sum(1 for a in envelope["annotations"] if a.get("status") == "open")
            if opened:
                open_counts[stored_note] = opened

        selected: list[dict] = []
        for envelope in envelopes:
            stored_note = str(envelope.get("note_path") or "")
            if not stored_note or (note_path is not None and stored_note != note_path):
                continue
            text = _note_text(config, stored_note)
            # One hash per note, not per annotation: relocation compares against the same bytes
            # for every remark on a note, and rehashing per row would read the file N times.
            note_hash = content_hash(config.vault, stored_note) if text is not None else None
            for stored in envelope["annotations"]:
                if not isinstance(stored, dict):
                    continue
                if status is not AnnotationFilter.ALL and stored.get("status", "open") != status.value:
                    continue
                selected.append(_item(stored, stored_note, text, note_hash))
        # Stable and meaningful: the note first, then the position in it, then creation order.
        selected.sort(key=lambda item: (item["note_path"], *_item_order(item)))
        return AnnotationListResponse(
            note_path=note_path,
            content_hash=content_hash(config.vault, note_path) if note_path else None,
            annotations=selected,
            open_counts=open_counts,
        )

    @router.post("/annotations", response_model=AnnotationItem)
    async def create_annotation(body: AnnotationCreateRequest) -> dict:
        """Store one review remark and return it as written.

        A workspace write, deliberately: the human UI's annotations must not manufacture Git
        commits (ADR 0005). The comment goes into the managed-area file only — the note's bytes
        are never touched.
        """
        note_path = _note_rel(config, body.path)
        try:
            created = annotations.create(
                config.vault,
                note_path,
                scope=body.scope.value,
                tag=body.tag.value,
                anchor=body.anchor.model_dump() if body.anchor is not None else None,
                comment=body.comment,
            )
        except ValueError as e:
            raise _translate(e) from e
        return _item(created, note_path, _note_text(config, note_path))

    @router.post("/annotations/migrate", response_model=AnnotationMigrateResponse)
    async def migrate_annotations(body: AnnotationMigrateRequest) -> dict:
        """Carry a note's annotations to the path the host just renamed it to.

        This is the `vault.on('rename')` hook's route: Obsidian's file tree renames a note and
        the panel only then tells the server, so the two writes cannot share a transaction. The
        call is therefore commit-free on purpose — a human renaming a file is not an Ark
        operation (ADR 0005) — and it is safe to call when the note had no annotations at all.

        Afterwards the new path lists the remarks and the old path lists nothing. A destination
        that already has its own annotation file is a 409: two notes' review records must never
        merge, and silently dropping either would lose work.
        """
        from_path = _stored_rel(config, body.from_path)
        to_path = _stored_rel(config, body.to_path)
        try:
            plan = annotations.migrate(config.vault, from_path, to_path)
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {
            "from_path": from_path,
            "to_path": to_path,
            "moved": len(plan.payload["annotations"]) if plan.payload else 0,
        }

    @router.patch("/annotations/{annotation_id}", response_model=AnnotationItem)
    async def update_annotation(annotation_id: str, body: AnnotationUpdateRequest) -> dict:
        """Edit one remark's words, its intent, or whether it is settled; answer with it.

        An omitted field means "leave it alone" — the panel sends only what the user changed, so
        a `PATCH` carrying just `status` cannot overwrite a comment someone else was editing.
        Resolving stamps `resolved_at`; reopening clears it (and `resolved_commit`) because a
        reopened remark is waiting again.
        """
        note_path = _note_rel(config, body.path)
        try:
            updated = annotations.update(
                config.vault,
                note_path,
                annotation_id,
                comment=body.comment,
                tag=body.tag.value if body.tag is not None else None,
                status=body.status.value if body.status is not None else None,
            )
        except annotations.AnnotationNotFound as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        except ValueError as e:
            raise _translate(e) from e
        return _item(updated, note_path, _note_text(config, note_path))

    @router.delete("/annotations/{annotation_id}", response_model=AnnotationDeleteResponse)
    async def delete_annotation(annotation_id: str, body: AnnotationDeleteRequest) -> AnnotationDeleteResponse:
        """Delete one remark; the note's file disappears with its last one.

        The note is named in the body because an annotation id is unique inside its note's file,
        not across the vault: `DELETE` cannot carry it any other way without a second lookup that
        could silently pick the wrong note's remark.
        """
        note_path = _note_rel(config, body.path)
        try:
            annotations.remove(config.vault, note_path, annotation_id)
        except annotations.AnnotationNotFound as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        except ValueError as e:
            raise _translate(e) from e
        return AnnotationDeleteResponse(
            note_path=note_path,
            annotation_id=annotation_id,
            file_removed=not (config.vault / annotations.annotation_rel(note_path)).exists(),
            open_remaining=_open_count(config, note_path),
        )

    @router.post("/annotations/clear-resolved", response_model=AnnotationClearResolvedResponse)
    async def clear_resolved(body: AnnotationClearResolvedRequest) -> AnnotationClearResolvedResponse:
        """Prune every settled remark on one note; answer with how many went.

        `0` is a real answer, not an error: "there was nothing to clean" is what the panel tells
        the user, and an error would make a harmless click look like a failure.
        """
        note_path = _note_rel(config, body.path)
        try:
            removed = annotations.clear_resolved(config.vault, note_path)
        except ValueError as e:
            raise _translate(e) from e
        return AnnotationClearResolvedResponse(note_path=note_path, removed=removed)

    @router.get("/annotations/export", response_model=AnnotationExportResponse)
    async def export_annotations(
        path: str, status: AnnotationFilter = AnnotationFilter.OPEN
    ) -> AnnotationExportResponse:
        """The note's remarks as one Markdown review sheet — what `复制` puts on the clipboard.

        `path` is required: a sheet that mixed notes would name several documents and instruct a
        reader to edit them all, which is not a request anyone can answer. Items are numbered in
        note order, so an unchanged note exports byte-identical text.
        """
        note_path = _note_rel(config, path)
        items = _items_of(config, note_path, status)
        return AnnotationExportResponse(
            note_path=note_path,
            status=status,
            count=len(items),
            markdown=annotations.export_markdown(note_path, items, status=status.value),
        )
