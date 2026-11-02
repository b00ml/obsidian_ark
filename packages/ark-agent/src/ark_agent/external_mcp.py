"""External MCP server connection management."""

import json
import os
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.client.stdio import StdioServerParameters, stdio_client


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

    content = mcp_json_path.read_text(encoding="utf-8")

    # Expand ${VAR} references
    expanded = expand_variables(content)

    # Return empty dict if expansion failed (undefined vars)
    if expanded is None:
        return {}

    try:
        config = json.loads(expanded)
        return config.get("mcpServers", {})
    except json.JSONDecodeError:
        return {}


def expand_variables(text: str) -> str | None:
    """Expand ${VAR} references in text with environment variables.

    Args:
        text: Text containing ${VAR} references

    Returns:
        Expanded text, or None if any variable is undefined
    """
    import re

    def replace_var(match):
        var_name = match.group(1)
        value = os.environ.get(var_name)
        if value is None:
            # Return None marker to signal undefined variable
            return None
        return value

    # Find all ${VAR} patterns
    pattern = r'\$\{([^}]+)\}'

    # Check if any variables are undefined
    for match in re.finditer(pattern, text):
        var_name = match.group(1)
        if var_name not in os.environ:
            return None

    # Expand all variables
    result = re.sub(pattern, replace_var, text)
    return result


class ExternalMCPManager:
    """Manages connections to external MCP servers."""

    def __init__(self, vault: Path):
        """Initialize external MCP manager.

        Args:
            vault: Path to the vault directory
        """
        self.vault = vault
        self.servers = {}
        self.tools = []
        self.connection_errors = {}

    async def connect_servers(self):
        """Connect to all external servers defined in mcp.json.

        Ignores ark-core server. Failures don't block other servers.
        Keeps connections alive until explicitly closed.
        """
        server_configs = read_mcp_config(self.vault)

        for server_name, config in server_configs.items():
            # Skip ark-core - it's handled by inprocess connection
            if server_name == "ark-core":
                continue

            try:
                # Connect to external MCP server via stdio
                params = StdioServerParameters(
                    command=config["command"],
                    args=config.get("args", []),
                    env=config.get("env", {})
                )

                # Create client with stdio_client generator directly
                client = Client(stdio_client(params))
                await client.__aenter__()

                # List tools from the server
                tools_result = await client.list_tools()

                # Store client and tools
                self.servers[server_name] = {
                    "client": client,
                    "config": config,
                    "tools": tools_result.tools
                }

                # Add tools to global list (they'll be prefixed when formatting for LiteLLM)
                self.tools.extend(tools_result.tools)

            except Exception as e:
                # Record error but continue with other servers
                self.connection_errors[server_name] = str(e)

    async def close_servers(self):
        """Close all external MCP server connections."""
        for server_name, server_data in self.servers.items():
            try:
                client = server_data["client"]
                # Exit client context
                await client.__aexit__(None, None, None)
            except Exception:
                # Ignore cleanup errors
                pass
