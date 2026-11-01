"""Usage tracking for agent sessions."""

import json
import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass
class UsageStats:
    """Token usage statistics."""

    session_tokens: int = 0
    daily_tokens: int = 0
    last_reset: str = ""


class UsageTracker:
    """Tracks agent token usage with daily limits."""

    def __init__(self, vault: Path):
        self.vault = vault
        self.usage_file = vault / ".ark" / "agent-usage.json"
        self._lock = threading.Lock()
        self._ensure_usage_file()

    def _ensure_usage_file(self) -> None:
        """Ensure .ark directory and usage file exist."""
        ark_dir = self.vault / ".ark"
        ark_dir.mkdir(exist_ok=True)
        if not self.usage_file.exists():
            self._write_usage({"sessions": {}, "daily": {"tokens": 0, "date": str(date.today())}})

    def _read_usage(self) -> dict:
        """Read usage file."""
        try:
            return json.loads(self.usage_file.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {"sessions": {}, "daily": {"tokens": 0, "date": str(date.today())}}

    def _write_usage(self, data: dict) -> None:
        """Write usage file."""
        self.usage_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def add_tokens(self, session_id: str, tokens: int) -> None:
        """Add tokens to session and daily totals."""
        with self._lock:
            data = self._read_usage()

            # Reset daily tokens if date changed
            today = str(date.today())
            if data["daily"]["date"] != today:
                data["daily"] = {"tokens": 0, "date": today}

            # Update session tokens
            if session_id not in data["sessions"]:
                data["sessions"][session_id] = {"tokens": 0}
            data["sessions"][session_id]["tokens"] += tokens

            # Update daily tokens
            data["daily"]["tokens"] += tokens

            self._write_usage(data)

    def get_session_tokens(self, session_id: str) -> int:
        """Get total tokens used by session."""
        with self._lock:
            data = self._read_usage()
            return data["sessions"].get(session_id, {}).get("tokens", 0)

    def get_daily_tokens(self) -> int:
        """Get total tokens used today."""
        with self._lock:
            data = self._read_usage()
            today = str(date.today())
            if data["daily"]["date"] != today:
                return 0
            return data["daily"]["tokens"]

    def check_budget(self, session_id: str, session_limit: int | None, daily_limit: int | None) -> tuple[bool, str]:
        """Check if adding more tokens would exceed budget.

        Returns:
            (allowed, reason) - allowed is True if within budget, reason explains if not.
        """
        with self._lock:
            data = self._read_usage()

            # Check daily limit
            today = str(date.today())
            daily_tokens = 0 if data["daily"]["date"] != today else data["daily"]["tokens"]
            if daily_limit is not None and daily_tokens >= daily_limit:
                return False, f"Daily token limit reached ({daily_tokens}/{daily_limit})"

            # Check session limit
            session_tokens = data["sessions"].get(session_id, {}).get("tokens", 0)
            if session_limit is not None and session_tokens >= session_limit:
                return False, f"Session token limit reached ({session_tokens}/{session_limit})"

            return True, ""
