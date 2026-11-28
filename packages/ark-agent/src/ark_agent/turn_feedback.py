"""Question-answer turn feedback: the sidecar log `<vault>/.ark/turn-feedback.jsonl`.

A rating on a chat bubble is not long-term-memory feedback: `ark/feedback.jsonl` is
Core's confirmation log for memory entries and stays strictly untouched here. This
sidecar records how one finished turn was received, next to the traces it can point
at (`.ark/traces/<day>/<turn_id>.json`). Like the rest of `.ark/` it is outside Git,
so a thumbs-down never lands in the vault's history.

One JSON object per line::

    {"turn_id": "...", "rating": "down", "category": "答非所问", "reason": "...",
     "session_id": "...", "recorded_at": "...", "trace_path": ".ark/traces/.../x.json" | null}

`trace_path` is vault-relative and names the turn's trace file when one exists, so
the offline promotion (`evals/loop.py promote-feedback`) can find the trajectory
without re-guessing where the agent put it.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from ark_core.trace_view import find_trace

#: The only ratings the sidecar knows. Anything else is refused at the endpoint,
#: not silently rewritten here.
VALID_RATINGS = ("up", "down")


class TurnFeedbackStore:
    """Appends and lists turn-feedback records; the JSONL file is the only state."""

    def __init__(self, vault: Path):
        self.vault = Path(vault)
        self.path = self.vault / ".ark" / "turn-feedback.jsonl"
        self._lock = threading.Lock()

    def record(
        self,
        *,
        turn_id: str,
        rating: str,
        category: str | None = None,
        reason: str | None = None,
        session_id: str | None = None,
    ) -> dict:
        """Append one rating and return it as written.

        The trace annotation is computed at write time: whether `.ark/traces/` holds
        the turn's trajectory file is a fact about the vault *now*, and the record is
        what the promotion later reads.
        """
        entry = {
            "turn_id": turn_id,
            "rating": rating,
            "category": category,
            "reason": reason,
            "session_id": session_id,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "trace_path": self._trace_path(turn_id),
        }
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def list(self, *, limit: int = 20, rating: str | None = None) -> list[dict]:
        """Records newest first, optionally filtered by rating, capped at `limit`."""
        records = self._read()
        if rating is not None:
            records = [entry for entry in records if entry.get("rating") == rating]
        records.reverse()  # newest first: the file is append-ordered
        return records[: max(0, limit)]

    def _read(self) -> list[dict]:
        """Every parseable record, oldest first. A corrupt line never breaks the rest."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError:
            return []
        records: list[dict] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                records.append(parsed)
        return records

    def _trace_path(self, turn_id: str) -> str | None:
        """The turn's trace file, vault-relative, when it exists."""
        found = find_trace(self.vault, turn_id)
        if found is None:
            return None
        try:
            return found.resolve().relative_to(self.vault.resolve()).as_posix()
        except ValueError:
            return found.as_posix()
