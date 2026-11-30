"""Tool call confirmation logic, decided by the trusted tool contract.

A tool's confirmation is not read from its name. The trusted registry that published the
tool declares its `side_effect` in `_meta.ark` (`ark_core.contract`), and that declaration
alone decides:

- `read` runs without asking;
- `vault_write` runs without asking, because the turn's Git snapshot is the safety net;
- `external_write` asks, unless `[actions] auto_approve` already allows that tool.

A tool that publishes no contract is treated as `external_write`: a user-configured external
MCP server declares its own metadata, which is never trusted, and an unclassified tool may
act outside the vault.
"""

import fnmatch
import os
import uuid
from datetime import datetime, timedelta
from typing import Any

from ark_core import contract

from ark_agent import annotations_tools

DEFAULT_EXPIRY_SECONDS = 15 * 60

# The agent's own built-in tools. They are published by this process, not by an MCP server, so
# their contract is declared here - the same trust level as Core's registry, and still a
# declaration rather than an inference from the tool's name. `docs/testing.md` pins the rule:
# a new local meta tool is registered here *and* in `ark_agent.toolsets.META_TOOL_NAMES`.
LOCAL_TOOLS = {
    "ark_load_skill": contract.contract(contract.READ, contract.CORE),
    # Activation only changes which schemas this process offers next step; it touches no data.
    "ark_enable_toolset": contract.contract(contract.READ, contract.CORE),
    # The working plan lives in this process's system area; a call rewrites a draft, not data.
    "ark_plan": contract.contract(contract.READ, contract.CORE),
}

# The agent's other in-process tools: published by this process like the meta tools, but *not*
# always mounted (they belong to a lazy on-demand group) and deliberately absent from
# `LOCAL_TOOLS`, because that table is what `_parallel_batch` treats as "answers this step, so
# never concurrent". `ark_annotations_list` is a plain `read` and must be able to run beside
# `outline`; declaring it a meta tool would serialize it for no reason.
INPROCESS_TOOLS = {
    published["name"]: published["meta"] for published in annotations_tools.published()
}

#: Every tool this process answers itself, with its trusted contract.
AGENT_TOOLS = {**LOCAL_TOOLS, **INPROCESS_TOOLS}


def pending_expiry_seconds() -> float:
    """Pending-action lifetime; ARK_AGENT_PENDING_EXPIRY_SECONDS shortens it for tests."""
    return float(os.environ.get("ARK_AGENT_PENDING_EXPIRY_SECONDS", DEFAULT_EXPIRY_SECONDS))


def side_effect_of(tool_name: str, contract_meta: dict[str, Any] | None) -> str:
    """The side effect a tool is confirmed by: its trusted declaration, else the conservative one.

    `contract_meta` is the tool's `_meta` as published by the trusted registry, and is None
    for an external `mcp.json` tool or for any tool that declared nothing.
    """
    declared = contract.parse(AGENT_TOOLS.get(tool_name) or contract_meta)
    return declared["side_effect"] if declared else contract.EXTERNAL_WRITE


def needs_confirmation(
    tool_name: str,
    auto_approve: list[str] | None = None,
    contract_meta: dict[str, Any] | None = None,
) -> bool:
    """Whether a call to `tool_name` must wait for the user's decision.

    Args:
        tool_name: Full tool name (e.g. "mcp__test-server__write_file")
        auto_approve: List of wildcard patterns for tools that don't need confirmation
        contract_meta: The trusted `_meta` the publishing registry declared for this tool
    """
    side_effect = side_effect_of(tool_name, contract_meta)
    if side_effect != contract.EXTERNAL_WRITE:
        return False
    if auto_approve:
        for pattern in auto_approve:
            if fnmatch.fnmatch(tool_name, pattern):
                return False
    return True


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
        self.decision_reason: str | None = None  # the note the user attached, when they decide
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
