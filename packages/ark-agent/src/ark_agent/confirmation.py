"""Tool call confirmation logic."""

import fnmatch
import os
from pathlib import Path
from typing import Any
import uuid
import asyncio
from datetime import datetime, timedelta


DEFAULT_EXPIRY_SECONDS = 15 * 60


def pending_expiry_seconds() -> float:
    """Pending-action lifetime; ARK_AGENT_PENDING_EXPIRY_SECONDS shortens it for tests."""
    return float(os.environ.get("ARK_AGENT_PENDING_EXPIRY_SECONDS", DEFAULT_EXPIRY_SECONDS))


class PendingAction:
    """A tool call awaiting user confirmation."""

    def __init__(self, tool_name: str, arguments: dict[str, Any], call_id: str):
        self.action_id = str(uuid.uuid4())
        self.tool_name = tool_name
        self.arguments = arguments
        self.call_id = call_id
        self.created_at = datetime.now()
        self.expires_at = self.created_at + timedelta(seconds=pending_expiry_seconds())
        self.decision_future: asyncio.Future[str] = asyncio.Future()

    def is_expired(self) -> bool:
        """Check if this action has expired."""
        return datetime.now() >= self.expires_at

    async def wait_for_decision(self, timeout: float | None = None) -> str:
        """Wait for user decision (approve/reject) or timeout.

        Returns:
            "approve", "reject", or "expired"
        """
        if self.is_expired():
            return "expired"

        try:
            # Calculate remaining time until expiry
            remaining = (self.expires_at - datetime.now()).total_seconds()
            wait_time = timeout if timeout is not None else remaining

            decision = await asyncio.wait_for(self.decision_future, timeout=wait_time)
            return decision
        except asyncio.TimeoutError:
            return "expired"

    def resolve(self, decision: str) -> bool:
        """Resolve with the user's decision; False if already decided or expired."""
        if self.decision_future.done() or self.is_expired():
            return False
        self.decision_future.set_result(decision)
        return True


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
