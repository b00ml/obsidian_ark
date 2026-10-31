"""The MCP server app. Tools are registered by `create_server`."""

from mcp.server.mcpserver import MCPServer

from ark_core import index, vault
from ark_core.config import Config


def create_server(config: Config) -> MCPServer:
    mcp = MCPServer("ark")
    vault.register(mcp, config)
    index.register(mcp, config)
    return mcp


def serve(config: Config) -> None:
    create_server(config).run("streamable-http", host=config.host, port=config.port)
