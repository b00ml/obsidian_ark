"""Run log for agent turns."""

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path


SENSITIVE_ENV_PARTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH", "CREDENTIAL", "API")
DROPPED_KEYS = ("authorization", "cookie", "set-cookie", "x-api-key")


def collect_env_credentials() -> dict[str, str]:
    """Collect credential values from environment variables.

    Returns dict mapping value -> env var name, for redaction.
    """
    credentials: dict[str, str] = {}  # read per call: the vault .env is loaded after the log is built

    for key, value in os.environ.items():
        # Check if env var name suggests it contains a credential
        if any(pattern in key.upper() for pattern in SENSITIVE_ENV_PARTS):
            if value and len(value) > 4:  # Skip empty or trivial values
                credentials[value] = key

    return credentials


def redact(value):
    """Redact credentials from a value (recursively for dicts/lists)."""
    if isinstance(value, dict):
        result = {}
        for k, v in value.items():
            # Skip Authorization headers entirely
            if str(k).lower() in DROPPED_KEYS:
                continue
            result[k] = redact(v)
        return result
    elif isinstance(value, list):
        return [redact(item) for item in value]
    elif isinstance(value, str):
        # Replace credential values with env var placeholders
        redacted = value
        for cred_value, env_name in collect_env_credentials().items():
            if cred_value in redacted:
                redacted = redacted.replace(cred_value, f"${env_name}")
        return redacted
    else:
        return value


class RunLog:
    """Writes agent run log entries to .ark/agent-runs.jsonl.

    Logs turn start/end, tool calls, and token usage. Redacts credentials
    (Authorization headers, API keys from env vars).
    """

    def __init__(self, vault: Path):
        self.vault = vault
        self.log_file = vault / ".ark" / "agent-runs.jsonl"
        self._lock = threading.Lock()
        self._ensure_log_file()

    def _ensure_log_file(self) -> None:
        """Ensure .ark directory exists."""
        ark_dir = self.vault / ".ark"
        ark_dir.mkdir(exist_ok=True)

    def _collect_env_credentials(self) -> dict[str, str]:
        return collect_env_credentials()

    def _redact_value(self, value):
        return redact(value)

    def _write_entry(self, entry: dict) -> None:
        """Write a log entry to the JSONL file."""
        with self._lock:
            with self.log_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def start_turn(self, session_id: str, messages: list[dict], turn_id: str | None = None) -> str:
        """Record turn start.

        Args:
            session_id: Session ID
            messages: Input messages (not logged, only used for context)
            turn_id: Pre-generated id to log the turn under. The HTTP layer names the
                turn before the stream starts so the first SSE event can carry the id;
                when nobody hands one in, a fresh one is generated here.

        Returns:
            turn_id for subsequent log calls
        """
        turn_id = turn_id or str(uuid.uuid4())
        entry = {
            "type": "turn_start",
            "id": turn_id,
            "session_id": session_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        self._write_entry(entry)
        return turn_id

    def record_tool_call(
        self,
        turn_id: str,
        tool_name: str,
        arguments: dict,
        success: bool,
    ) -> None:
        """Record a tool call.

        Args:
            turn_id: Turn ID from start_turn
            tool_name: Name of the tool called
            arguments: Tool arguments (will be redacted)
            success: Whether the tool call succeeded
        """
        entry = {
            "type": "tool_call",
            "turn_id": turn_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tool_name": tool_name,
            "arguments": self._redact_value(arguments),
            "success": success,
        }
        self._write_entry(entry)

    def end_turn(
        self,
        turn_id: str,
        input_tokens: int,
        output_tokens: int,
        error: str | None = None,
    ) -> None:
        """Record turn end with token usage.

        Args:
            turn_id: Turn ID from start_turn
            input_tokens: Input tokens used
            output_tokens: Output tokens used
            error: Optional error message
        """
        entry = {
            "type": "turn_end",
            "turn_id": turn_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }
        if error is not None:
            entry["error"] = error
        self._write_entry(entry)

    def record_confirmation(self, turn_id: str, tool_name: str, result: str, reason: str | None = None) -> None:
        """Record the outcome of a write confirmation: "approve", "reject" or "expired".

        `reason` is the optional note the user attached to the decision, recorded verbatim so the
        log shows what the model was told, not just which button was clicked.
        """
        entry = {
            "type": "confirmation",
            "turn_id": turn_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tool_name": tool_name,
            "result": result,
        }
        if reason is not None:
            entry["reason"] = reason
        self._write_entry(entry)
