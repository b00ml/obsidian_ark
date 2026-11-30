"""The `/v1/annotations` routes: the review remarks of one note, or of the vault.

Annotations are a human's review record, so their surface is HTTP only — ADR 0005 keeps them off
the external `/mcp` tool list entirely. Every payload this module puts on the wire is a model from
`ark_agent.contracts`; the storage rules (one versioned file per note under `ark/annotations/`, a
deleted file when nothing is left) live in `ark_core.annotations`.

Two boundaries matter here and are enforced at the route, not left to callers:

- a `path` goes through Core's path guard, so neither `../outside.md` nor Ark's own
  `ark/annotations/…` can be read or written through this API;
- an unknown note is a 404 that names it, never an empty list — "no annotations" and "no such
  note" are different answers, and a host that conflates them offers an action that cannot work.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException

from ark_agent.contracts import AnnotationCreateRequest, AnnotationItem, AnnotationListResponse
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


def _item(stored: dict, note_path: str, text: str | None) -> dict:
    """One stored annotation plus the facts that depend on the note as it is right now."""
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
    line_range = annotations.line_range(text, item["anchor"]) if text is not None else None
    item["line_range"] = line_range
    # Ticket 03 owns the elastic relocation and the `原文已变动` heading fallback; until then a
    # passage the note no longer contains reads as drifted rather than silently pointing nowhere.
    item["drifted"] = item["anchor"] is not None and line_range is None
    return item


def attach_annotation_routes(router: APIRouter, config: Config) -> None:
    """Add the annotation routes to the shared `/v1` router.

    Registered from `v1.create_router`, so the committed OpenAPI snapshot exports them and a
    later route or field cannot appear on the wire without re-exporting that snapshot.
    """

    @router.get("/annotations", response_model=AnnotationListResponse)
    async def list_annotations(
        path: str | None = None, status: str = "open"
    ) -> AnnotationListResponse:
        """The review remarks of one note (`path`) or of the whole vault, filtered by status.

        `status` is `open` (default), `resolved`, or `all`. `open_counts` reports every note in
        scope, whatever `status` filtered, so a tab badge and its filter tallies never disagree.
        """
        if status not in ("open", "resolved", "all"):
            raise HTTPException(
                status_code=422, detail="status must be 'open', 'resolved' or 'all'"
            )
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
            for stored in envelope["annotations"]:
                if not isinstance(stored, dict):
                    continue
                if status != "all" and stored.get("status", "open") != status:
                    continue
                selected.append(_item(stored, stored_note, text))
        # Stable and meaningful: the note first, then the position in it, then creation order.
        selected.sort(
            key=lambda item: (
                item["note_path"],
                item["line_range"][0] if item["line_range"] else -1,
                item["created_at"],
            )
        )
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
            raise HTTPException(status_code=422, detail=str(e)) from e
        return _item(created, note_path, _note_text(config, note_path))
