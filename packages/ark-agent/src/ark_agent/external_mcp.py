"""The user's own MCP servers from `mcp.json`, held for the life of the service.

A connection lives as long as `ark serve`, not as long as one turn. That is what makes a turn
survive a confirmation card: the card pauses one HTTP request, an approval arrives in a *second*
one, and the child that answered before must be the child that answers after. An `AsyncExitStack`
per turn could not do that (and an MCP `Client` cannot be exited from another task at all - see
`ark_core.child_mcp`), so each server is a `ChildMCP` with a keeper task of its own.

Three rules shape what a host and a model see:

- **A server that is not serving is named, with a category and a next step.** It is never silently
  dropped: `/v1/models` reports it, and the agent puts it in front of the model so it knows which
  tools are missing instead of discovering the absence halfway through a task.
- **One broken server never costs the others.** Each connection is independent; a failure to start
  is recorded and skipped.
- **A broken call is reconnected, never replayed.** A user-configured server's tools are *not*
  trusted (`ark_agent.confirmation` treats every one as `external_write`), so Ark cannot know that
  repeating a call is safe. It restarts the child and tells the caller to verify before retrying.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from mcp.client.stdio import StdioServerParameters
from mcp.types import CallToolResult, Tool

from ark_core import child_mcp
from ark_core.child_mcp import ChildFailure, ChildMCP

log = logging.getLogger(__name__)

# A command that cannot be found fails in well under a second; a server that has to boot a runtime
# gets a little longer. Beyond that it is not coming, and the turn should not wait for it.
START_TIMEOUT_SECONDS = 15.0


def read_mcp_config(vault: Path) -> dict[str, Any]:
    """Read mcp.json from vault root with ${VAR} expansion.

    Args:
        vault: Path to the vault directory

    Returns:
        Dict with mcpServers configuration, or empty dict if file doesn't exist

    Skips servers with undefined environment variables.
    """
    mcp_json_path = vault / "mcp.json"
    if not mcp_json_path.exists():
        return {}

    try:
        config = json.loads(mcp_json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        log.warning("mcp.json is not valid JSON; no external MCP servers loaded")
        return {}

    servers = {}
    for name, server in config.get("mcpServers", {}).items():
        missing: list[str] = []
        expanded = _expand_value(server, missing)
        if missing:
            log.warning(
                "skipping MCP server %r: undefined variable(s) %s", name, ", ".join(sorted(set(missing)))
            )
            continue
        servers[name] = expanded
    return servers


def _expand_value(value: Any, missing: list[str]) -> Any:
    """Expand ${VAR} in every string inside value; names of undefined variables are added to missing."""
    if isinstance(value, str):
        def replace(match):
            var_name = match.group(1)
            if var_name not in os.environ:
                missing.append(var_name)
                return match.group(0)
            return os.environ[var_name]

        return re.sub(r"\$\{([^}]+)\}", replace, value)
    if isinstance(value, list):
        return [_expand_value(v, missing) for v in value]
    if isinstance(value, dict):
        return {k: _expand_value(v, missing) for k, v in value.items()}
    return value


class ExternalMCPManager:
    """The external MCP servers of one vault, connected for as long as the service runs.

    One manager is shared by every session of a service (`SessionManager` owns it), so a second
    message - or a resumed confirmation - reaches the child that is already running.
    """

    def __init__(self, vault: Path):
        self.vault = vault
        self.servers: dict[str, dict[str, Any]] = {}
        self.tools: list[Tool] = []
        # name -> {category, message, detail}: what is not serving, and why. `detail` is log-only.
        self.failures: dict[str, dict[str, str]] = {}
        self._children: dict[str, ChildMCP] = {}
        self._configs: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()

    @property
    def connection_errors(self) -> dict[str, list[str]]:
        """`/v1/models` shape: server name -> the messages a user may read."""
        return {
            name: [f"{failure['category']}: {failure['message']}" if failure.get("category") else failure["message"]]
            for name, failure in self.failures.items()
        }

    def status(self) -> dict[str, Any]:
        """Every configured server and whether it is serving, for diagnostics."""
        return {
            "connected": sorted(self.servers),
            "failed": {
                name: {"category": failure.get("category", ""), "message": failure.get("message", "")}
                for name, failure in self.failures.items()
            },
        }

    async def connect(self) -> None:
        """Connect every configured server, once. Safe to call again: a live child is kept."""
        async with self._lock:
            if self._children:
                return
            await self._connect_all()

    async def _connect_all(self) -> None:
        configs = read_mcp_config(self.vault)
        if not configs:
            return
        for name, config in configs.items():
            # ark-core is reached in-process, not through mcp.json; a stale entry is not an error.
            if name == "ark-core":
                continue
            if name in self._children:
                continue
            await self._start(name, config)

    async def _start(self, name: str, config: dict[str, Any]) -> ChildMCP | None:
        """Start one server, recording why it did not start instead of raising into the caller."""
        command = config.get("command")
        if not isinstance(command, str) or not command:
            self.failures[name] = {
                "category": child_mcp.CONFIG,
                "message": f"MCP server {name} has no command in mcp.json; add one and restart",
                "detail": "",
            }
            log.warning("mcp.json server %r has no command; skipped", name)
            return None
        params = StdioServerParameters(
            command=command,
            args=config.get("args", []),
            env=config.get("env", {}),
        )
        child = ChildMCP(name, params, errlog=None)
        try:
            listed = await child.start(timeout=START_TIMEOUT_SECONDS)
        except ChildFailure as failure:
            self.failures[name] = {
                "category": failure.category,
                "message": failure.message,
                "detail": failure.detail,
            }
            log.warning("MCP server %s is not available [%s]: %s | %s", name, failure.category, failure.message, failure.detail)
            await child.stop()
            return None
        self._children[name] = child
        self._configs[name] = config
        self.servers[name] = {"client": child, "config": config, "tools": listed}
        self.tools.extend(listed)
        self.failures.pop(name, None)
        log.info("MCP server %s connected: %s", name, ", ".join(t.name for t in listed) or "no tools")
        return child

    def client_for(self, server: str) -> ChildMCP | None:
        """The child serving `server`, or None when it is not connected."""
        return self._children.get(server)

    async def call(self, server: str, tool: str, arguments: dict[str, Any]) -> CallToolResult:
        """Run one external tool: reconnect once on a broken connection, never replay the call."""
        child = self._children.get(server)
        if child is None:
            return child_mcp.failed_tool(
                tool,
                ChildFailure(
                    child_mcp.UNAVAILABLE,
                    f"external MCP server {server} is not connected, so {tool} cannot run; "
                    "check mcp.json and the local service log, then restart the service",
                ),
            )
        try:
            return await child.call(tool, arguments)
        except ChildFailure as failure:
            if failure.category != child_mcp.CALL_FAILED:
                return child_mcp.failed_tool(tool, failure)
            log.warning("MCP server %s connection broke during %s: %s", server, tool, failure.detail)
            return await self._reconnect(server, child, tool, failure)

    async def _reconnect(self, server: str, child: ChildMCP, tool: str, failure: ChildFailure) -> CallToolResult:
        """Restore the connection; report that the call itself was not re-sent, and why."""
        async with self._lock:
            try:
                listed = await child.restart(timeout=START_TIMEOUT_SECONDS)
            except ChildFailure as again:
                self.failures[server] = {
                    "category": again.category,
                    "message": again.message,
                    "detail": again.detail,
                }
                self._children.pop(server, None)
                self.servers.pop(server, None)
                self._configs.pop(server, None)
                log.warning("MCP server %s could not be restarted [%s]: %s", server, again.category, again.detail)
                return child_mcp.failed_tool(
                    tool,
                    ChildFailure(
                        again.category,
                        f"external MCP server {server} stopped and could not be restarted, so {tool} "
                        "did not finish and was not replayed; check mcp.json and the local service log",
                        again.detail,
                    ),
                )
            self.servers[server] = {"client": child, "config": self._configs[server], "tools": listed}
            self.tools = [t for entry in self.servers.values() for t in entry["tools"]]
            self.failures.pop(server, None)
        return child_mcp.failed_tool(
            tool,
            ChildFailure(
                child_mcp.CALL_FAILED,
                f"the connection to external MCP server {server} broke during {tool}. The connection is "
                "restored, but the call may already have taken effect, so it was NOT replayed. Check the "
                "target system before trying again",
                failure.detail,
            ),
        )

    async def stop(self) -> None:
        """Stop every external child; no process outlives the service."""
        async with self._lock:
            for name, child in list(self._children.items()):
                try:
                    await child.stop()
                except BaseException as e:  # one child's teardown must not strand the others
                    log.warning("MCP server %s did not stop cleanly: %s", name, child_mcp.redact(e))
            self._children.clear()
            self.servers.clear()
            self._configs.clear()
            self.tools = []
