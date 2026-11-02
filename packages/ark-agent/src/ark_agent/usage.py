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
    """Tracks agent token usage with daily limits.

    Session usage is kept in memory only. Daily usage is persisted to
    agent-daily-usage.json in .ark/, separate from extract-usage.json.
    """

    def __init__(self, vault: Path):
        self.vault = vault
        self.daily_usage_file = vault / ".ark" / "agent-daily-usage.json"
        self._lock = threading.Lock()
        self._session_tokens: dict[str, int] = {}  # In-memory only
        self._ensure_daily_file()

    def _ensure_daily_file(self) -> None:
        """Ensure .ark directory and daily usage file exist."""
        ark_dir = self.vault / ".ark"
        ark_dir.mkdir(exist_ok=True)
        if not self.daily_usage_file.exists():
            self._write_daily({"tokens": 0, "date": str(date.today())})

    def _read_daily(self) -> dict:
        """Read daily usage file."""
        try:
            return json.loads(self.daily_usage_file.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {"tokens": 0, "date": str(date.today())}

    def _write_daily(self, data: dict) -> None:
        """Write daily usage file."""
        self.daily_usage_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def add_tokens(self, session_id: str, tokens: int) -> None:
        """Add tokens to session and daily totals.

        Session tokens are kept in memory. Daily tokens are persisted.
        """
        with self._lock:
            # Update session tokens (in memory)
            if session_id not in self._session_tokens:
                self._session_tokens[session_id] = 0
            self._session_tokens[session_id] += tokens

            # Update daily tokens (persisted)
            daily_data = self._read_daily()
            today = str(date.today())

            # Reset if date changed
            if daily_data["date"] != today:
                daily_data = {"tokens": 0, "date": today}

            daily_data["tokens"] += tokens
            self._write_daily(daily_data)

    def get_session_tokens(self, session_id: str) -> int:
        """Get total tokens used by session (from memory)."""
        with self._lock:
            return self._session_tokens.get(session_id, 0)

    def get_daily_tokens(self) -> int:
        """Get total tokens used today (from disk)."""
        with self._lock:
            daily_data = self._read_daily()
            today = str(date.today())
            if daily_data["date"] != today:
                return 0
            return daily_data["tokens"]

    def check_budget(self, session_id: str, session_limit: int | None, daily_limit: int | None) -> tuple[bool, str]:
        """Check if adding more tokens would exceed budget.

        Returns:
            (allowed, reason) - allowed is True if within budget, reason explains if not.
        """
        with self._lock:
            # Check daily limit
            daily_data = self._read_daily()
            daily_tokens = daily_data["tokens"] if daily_data["date"] == str(date.today()) else 0
            if daily_limit is not None and daily_tokens >= daily_limit:
                return False, f"Daily token limit reached ({daily_tokens}/{daily_limit})"

            # Check session limit
            session_tokens = self._session_tokens.get(session_id, 0)
            if session_limit is not None and session_tokens >= session_limit:
                return False, f"Session token limit reached ({session_tokens}/{session_limit})"

            return True, ""
