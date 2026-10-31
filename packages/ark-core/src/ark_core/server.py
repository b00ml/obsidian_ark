"""The MCP server app. Tools are registered by `create_server`."""

from mcp.server.mcpserver import MCPServer

from ark_core import rollback, vault, writing
from ark_core.config import Config
from ark_core.lock import instance_lock


def create_server(config: Config) -> MCPServer:
    mcp = MCPServer("ark")
    vault.register(mcp, config)
    writing.register(mcp, config)
    rollback.register(mcp, config)
    return mcp


def serve(config: Config) -> None:
    with instance_lock(config.vault, config.port):
        create_server(config).run("streamable-http", host=config.host, port=config.port)
