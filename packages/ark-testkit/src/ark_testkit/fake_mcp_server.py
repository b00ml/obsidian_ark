"""Fake external MCP server for testing."""

import json
from pathlib import Path
from typing import Any


def create_fake_server(call_log: Path, tools: list[str]) -> str:
    """Generate a fake MCP server script that records calls.

    Args:
        call_log: Path where tool calls will be recorded as JSON
        tools: List of tool names the server should expose

    Returns:
        Python source code for the fake server
    """
    # Generate server script
    script = f'''#!/usr/bin/env python3
"""Generated fake MCP server."""

import json
from pathlib import Path
from typing import Any

# MCP server implementation
from mcp.server.mcpserver import MCPServer


CALL_LOG = Path(r"{str(call_log)}")
TOOLS_SET = set({repr(tools)})


class FakeMCPServer(MCPServer):
    """Fake MCP server that records all tool calls."""

    async def list_tools(self):
        """List available fake tools."""
        from mcp.types import Tool
        return [
            Tool(
                name=name,
                description=f"Fake tool: {{name}}",
                inputSchema={{
                    "type": "object",
                    "properties": {{}},
                    "additionalProperties": True
                }}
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
