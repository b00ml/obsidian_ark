"""Drive an MCP extension as a subprocess over stdio, like a host does."""

import asyncio
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import CallToolResult


class StdioExtension:
    """Each call launches a fresh extension process, runs it, and shuts it down.

    The process gets `env` on top of the MCP client's minimal default environment
    (enough to start Python); nothing else from the test process leaks in. Its stderr
    goes to `log`, so tests can assert what the extension wrote there.
    """

    def __init__(self, command: list[str], env: dict[str, str], log: Path):
        self.command = command
        self.env = env
        self.log = log

    def _client(self, errlog) -> Client:
        params = StdioServerParameters(command=self.command[0], args=self.command[1:], env=self.env)
        return Client(stdio_client(params, errlog=errlog))

    def call(self, tool: str, **arguments) -> CallToolResult:
        async def run() -> CallToolResult:
            with self.log.open("ab") as errlog:
                async with self._client(errlog) as client:
                    return await client.call_tool(tool, arguments)

        return asyncio.run(run())

    def tools(self):
        """The tools the extension publishes, as MCP `Tool` objects."""

        async def run():
            with self.log.open("ab") as errlog:
                async with self._client(errlog) as client:
                    return (await client.list_tools()).tools

        return asyncio.run(run())

    def text(self, tool: str, **arguments) -> str:
        """Call a tool and return its text; fails the test if the tool errored."""
        result = self.call(tool, **arguments)
        assert not result.is_error, result.content
        return result.content[0].text

    @property
    def log_text(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace") if self.log.exists() else ""
