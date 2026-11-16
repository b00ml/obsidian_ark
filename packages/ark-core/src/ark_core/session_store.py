"""Chat sessions on disk: what was said in this vault, so a restart does not lose it.

A session is conversation-level only — the user's words, the assistant's answer, which tools ran and
whether they worked, the snapshot it produced, and what it cost. Tool results are deliberately not
stored: replaying a stale search result into a later turn would mislead the model, and the full body
is already in `.ark/traces/` under the same `turn_id`.

One file per session, rewritten whole at the end of every turn (`tmp.replace`), which keeps a write
amplification of a few KB per turn and leaves no half-written file behind.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

TITLE_CHARS = 24
SESSION_DIR = "sessions"


def session_root(vault: Path) -> Path:
    """Where sessions live: `<vault>/.ark/sessions`."""
    return vault / ".ark" / SESSION_DIR


def record_path(vault: Path, session_id: str) -> Path:
    return session_root(vault) / f"{session_id}.json"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def auto_title(turns: list[dict]) -> str:
    """The first thing the user said, shortened. Never a timestamp.

    A date says nothing about what the conversation was about, and two conversations in the same
    minute would look identical in the drawer. When there is nothing to quote yet the title stays
    deliberately empty, so the caller (and the panel) can show its own "unnamed" wording.
    """
    for turn in turns:
        text = str(turn.get("user") or "").strip()
        if text == "":
            continue
        flat = " ".join(text.split())
        return flat if len(flat) <= TITLE_CHARS else f"{flat[:TITLE_CHARS]}…"
    return ""


def _session_id_from(path: Path) -> str:
    return path.stem


def load(vault: Path, session_id: str) -> dict | None:
    """One session record, or None when it is missing or unreadable."""
    path = record_path(vault, session_id)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def save(vault: Path, record: dict) -> Path:
    """Write a record atomically."""
    path = record_path(vault, str(record["session_id"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def new_record(session_id: str) -> dict:
    now = _now()
    return {
        "session_id": session_id,
        "title": "",
        "title_source": "auto",
        "created_at": now,
        "updated_at": now,
        "turns": [],
        "totals": {"turns": 0, "input": 0, "output": 0},
    }


def append_turn(vault: Path, session_id: str, turn: dict) -> dict:
    """Add one finished turn to the session file and return the updated record."""
    record = load(vault, session_id) or new_record(session_id)
    turns = record.setdefault("turns", [])
    turns.append(turn)

    totals = record.setdefault("totals", {"turns": 0, "input": 0, "output": 0})
    usage = turn.get("usage") or {}
    totals["turns"] = len(turns)
    totals["input"] = int(totals.get("input") or 0) + int(usage.get("input") or 0)
    totals["output"] = int(totals.get("output") or 0) + int(usage.get("output") or 0)

    # A title the user wrote is theirs; only fill in the automatic one.
    if record.get("title_source") != "user" or not record.get("title"):
        record["title"] = auto_title(turns)
        record["title_source"] = "auto"
    record["updated_at"] = str(turn.get("at") or _now())
    save(vault, record)
    return record


def rename(vault: Path, session_id: str, title: str) -> dict | None:
    """Set a title the user chose, which later turns will not overwrite."""
    record = load(vault, session_id)
    if record is None:
        return None
    record["title"] = title.strip()[:80]
    record["title_source"] = "user"
    record["updated_at"] = _now()
    save(vault, record)
    return record


def delete(vault: Path, session_id: str) -> bool:
    """Remove a session file. Traces are kept: they are the evidence, this is the transcript."""
    path = record_path(vault, session_id)
    try:
        path.unlink()
        return True
    except OSError:
        return False


def summary_row(record: dict) -> dict:
    """What a session list needs, without its turns."""
    totals = record.get("totals") or {}
    return {
        "session_id": record.get("session_id", ""),
        "title": record.get("title", ""),
        "updated_at": record.get("updated_at", ""),
        "turns": len(record.get("turns") or []),
        "tokens": int(totals.get("input") or 0) + int(totals.get("output") or 0),
    }


def list_sessions(vault: Path, limit: int = 20) -> list[dict]:
    """Recent sessions, newest first. An unreadable file is skipped, not fatal."""
    root = session_root(vault)
    if not root.is_dir():
        return []
    rows: list[dict] = []
    for path in root.glob("*.json"):
        record = load(vault, _session_id_from(path))
        if record is None:
            continue
        rows.append(summary_row(record))
    rows.sort(key=lambda row: row["updated_at"], reverse=True)
    return rows[:limit] if limit > 0 else rows


def prune(vault: Path, keep: int = 200) -> int:
    """Keep the newest `keep` sessions and delete the rest."""
    root = session_root(vault)
    if not root.is_dir():
        return 0
    paths = sorted(root.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    removed = 0
    for path in paths[max(keep, 0) :]:
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def flatten(record: dict) -> list[dict]:
    """A record's turns as chat messages, for hydrating an agent.

    Only the two roles the model needs: its own tool calls of a past turn are not replayed, because
    they belong to that turn's trace.
    """
    messages: list[dict] = []
    for turn in record.get("turns") or []:
        user = str(turn.get("user") or "")
        if user != "":
            messages.append({"role": "user", "content": user})
        assistant = str(turn.get("assistant") or "")
        if assistant != "":
            messages.append({"role": "assistant", "content": assistant})
    return messages
