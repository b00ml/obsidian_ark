"""Tool call confirmation logic."""

import fnmatch
import os
import uuid
from datetime import datetime, timedelta
from typing import Any

DEFAULT_EXPIRY_SECONDS = 15 * 60


def pending_expiry_seconds() -> float:
    """Pending-action lifetime; ARK_AGENT_PENDING_EXPIRY_SECONDS shortens it for tests."""
    return float(os.environ.get("ARK_AGENT_PENDING_EXPIRY_SECONDS", DEFAULT_EXPIRY_SECONDS))


class PendingAction:
    """A tool call paused for user confirmation, with the saved state of the turn it belongs to."""

    def __init__(self, tool_name: str, arguments: dict[str, Any], call_id: str, state: Any):
        self.action_id = str(uuid.uuid4())
        self.tool_name = tool_name
        self.arguments = arguments
        self.call_id = call_id
        self.state = state
        self.created_at = datetime.now()
        self.expires_at = self.created_at + timedelta(seconds=pending_expiry_seconds())
        self.status = "pending"  # pending | approve | reject | expired
        self.timer = None

    def claim(self, decision: str) -> str | None:
        """Take the decision. Returns None on success, else why the id can no longer be decided (409)."""
        if self.status == "expired" or datetime.now() >= self.expires_at:
            return "action expired"
        if self.status != "pending":
            return f"action already decided ({self.status})"
        self.status = decision
        if self.timer:
            self.timer.cancel()
        return None


def needs_confirmation(tool_name: str, auto_approve: list[str] | None = None) -> bool:
    """Check if a tool call needs user confirmation.

    Args:
        tool_name: Full tool name (e.g., "mcp__test-server__write_file")
        auto_approve: List of wildcard patterns for tools that don't need confirmation

    Returns:
        True if confirmation is needed, False otherwise
    """
    # ark-core tools and ark_load_skill never need confirmation
    if tool_name.startswith("mcp__ark-core__") or tool_name == "ark_load_skill":
        return False

    # Check auto_approve patterns
    if auto_approve:
        for pattern in auto_approve:
            if fnmatch.fnmatch(tool_name, pattern):
                return False

    # All other tools need confirmation
    return True
