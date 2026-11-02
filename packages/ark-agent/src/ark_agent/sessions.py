"""Session management for agent chat sessions."""

import asyncio
from contextlib import AsyncExitStack
from datetime import datetime, timedelta
from pathlib import Path

from ark_agent.agent import Agent
from ark_agent.external_mcp import ExternalMCPManager
from ark_agent.run_log import RunLog
from ark_agent.usage import UsageTracker
from ark_core.config import Config


class SessionManager:
    """Manages active agent chat sessions with timeout."""

    def __init__(
        self,
        config: Config,
        vault: Path,
        timeout_minutes: int = 30,
        usage_tracker: UsageTracker | None = None,
        run_log: RunLog | None = None,
    ):
        self.config = config
        self.vault = vault
        self.timeout_minutes = timeout_minutes
        self.usage_tracker = usage_tracker or UsageTracker(vault)
        self.run_log = run_log or RunLog(vault)
        self._sessions: dict[str, tuple[Agent, datetime]] = {}
        self._lock = asyncio.Lock()

        # Shared external MCP manager - probed once at init
        self.external_mcp = ExternalMCPManager(vault)
        self._mcp_probed = False

    async def _probe_mcp_connections_once(self):
        """Probe external MCP connections once at first use."""
        if self._mcp_probed:
            return

        async with AsyncExitStack() as stack:
            await self.external_mcp.connect_servers_in_stack(stack)
        self._mcp_probed = True

    async def get_or_create(self, session_id: str) -> Agent:
        """Get existing session or create new one."""
        async with self._lock:
            # Probe MCP connections once
            await self._probe_mcp_connections_once()

            # Clean up expired sessions first
            await self._cleanup_expired()

            if session_id in self._sessions:
                agent, _ = self._sessions[session_id]
                # Update last access time
                self._sessions[session_id] = (agent, datetime.now())
                return agent

            # Create new session with shared external_mcp
            agent = Agent(
                config=self.config,
                session_id=session_id,
                vault=self.vault,
                usage_tracker=self.usage_tracker,
                run_log=self.run_log,
                external_mcp=self.external_mcp,
            )
            self._sessions[session_id] = (agent, datetime.now())
            return agent

    async def _cleanup_expired(self) -> None:
        """Remove sessions that have timed out."""
        cutoff = datetime.now() - timedelta(minutes=self.timeout_minutes)
        expired = [sid for sid, (_, last_access) in self._sessions.items() if last_access < cutoff]
        for sid in expired:
            del self._sessions[sid]

    async def get(self, session_id: str) -> Agent | None:
        """Get existing session without creating."""
        async with self._lock:
            await self._cleanup_expired()
            if session_id in self._sessions:
                agent, _ = self._sessions[session_id]
                self._sessions[session_id] = (agent, datetime.now())
                return agent
            return None

    def find_pending(self, action_id: str):
        """The pending action with this id in any live session, or None."""
        for agent, _ in self._sessions.values():
            if action_id in agent.pending_actions:
                return agent.pending_actions[action_id]
        return None

    def count(self) -> int:
        """Return number of active sessions."""
        return len(self._sessions)
