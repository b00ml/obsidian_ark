"""Fake external MCP server for testing."""

from pathlib import Path


def create_fake_server(
    call_log: Path, tools: list[str], annotations: dict | None = None, sleep: dict | None = None
) -> str:
    """Generate a fake MCP server script that records calls.

    Args:
        call_log: Path where tool calls will be recorded as JSON
        tools: List of tool names the server should expose
        annotations: Optional tool name -> MCP annotations dict (for example readOnlyHint)
        sleep: Optional tool name -> seconds to stall inside the call before answering ("a call
            that never comes back in time")

    Returns:
        Python source code for the fake server
    """
    # Generate server script
    script = f'''#!/usr/bin/env python3
"""Generated fake MCP server."""

import asyncio
import json
from pathlib import Path
from typing import Any

# MCP server implementation
from mcp.server.mcpserver import MCPServer


CALL_LOG = Path(r"{str(call_log)}")
TOOLS_SET = set({repr(tools)})
ANNOTATIONS = {repr(annotations or {})}
SLEEP = {repr(sleep or {})}


class FakeMCPServer(MCPServer):
    """Fake MCP server that records all tool calls."""

    async def list_tools(self):
        """List available fake tools."""
        from mcp.types import Tool, ToolAnnotations
        return [
            Tool(
                name=name,
                description=f"Fake tool: {{name}}",
                inputSchema={{
                    "type": "object",
                    "properties": {{}},
                    "additionalProperties": True
                }},
                annotations=ToolAnnotations(**ANNOTATIONS[name]) if name in ANNOTATIONS else None
            )
            for name in TOOLS_SET
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any], context=None):
        """Record tool call and return fake result."""
        if name not in TOOLS_SET:
            raise ValueError(f"Unknown tool: {{name}}")

        # Record the call
        calls = []
        if CALL_LOG.exists():
            calls = json.loads(CALL_LOG.read_text(encoding="utf-8"))

        calls.append({{"tool": name, "arguments": arguments}})
        CALL_LOG.write_text(json.dumps(calls), encoding="utf-8")

        # A tool listed in SLEEP stalls here: the request was received, the answer is late.
        if name in SLEEP:
            await asyncio.sleep(SLEEP[name])

        # Return fake result
        from mcp.types import CallToolResult, TextContent
        return CallToolResult(
            content=[TextContent(type="text", text=f"Fake result from {{name}}")],
            is_error=False
        )


# Create fake server
mcp = FakeMCPServer("fake-external-server")


if __name__ == "__main__":
    # MCPServer.run() is synchronous and handles stdio automatically
    mcp.run()
'''
    return script
