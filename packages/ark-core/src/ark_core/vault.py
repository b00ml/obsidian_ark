"""Vault tools. Later tickets register their tools here too."""

from mcp.server.mcpserver import MCPServer

from ark_core.config import Config


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool()
    def read(path: str) -> str:
        """Read a note."""
        return (config.vault / path).read_text(encoding="utf-8")
