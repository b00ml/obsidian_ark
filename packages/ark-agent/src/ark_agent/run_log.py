"""Run log for agent turns."""

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path


class RunLog:
    """Writes agent run log entries to .ark/agent-runs.jsonl."""

    def __init__(self, vault: Path):
        self.vault = vault
        self.log_file = vault / ".ark" / "agent-runs.jsonl"
        self._lock = threading.Lock()
        self._ensure_log_file()

    def _ensure_log_file(self) -> None:
        """Ensure .ark directory exists."""
        ark_dir = self.vault / ".ark"
        ark_dir.mkdir(exist_ok=True)

    def write_entry(
        self,
        session_id: str,
        input_tokens: int,
        output_tokens: int,
        budget_ok: bool,
        error: str | None = None,
    ) -> None:
        """Write a run log entry."""
        entry = {
            "id": str(uuid.uuid4()),
            "session_id": session_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "budget_ok": budget_ok,
        }
        if error is not None:
            entry["error"] = error

        with self._lock:
            with self.log_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def get_entries(self, session_id: str) -> list[dict]:
        """Get all run log entries for a session."""
        if not self.log_file.exists():
            return []

        entries = []
        with self._lock:
            with self.log_file.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                        if entry.get("session_id") == session_id:
                            entries.append(entry)
                    except json.JSONDecodeError:
                        continue

        return entries
