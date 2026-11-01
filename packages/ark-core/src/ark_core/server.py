"""The MCP server app. Tools are registered by `create_server`."""

import sys

import uvicorn
from mcp.server.mcpserver import MCPServer

from ark_core import context, editing, extract, index, links, memory, rollback, threads, vault, writing
from ark_core.config import Config
from ark_core.init import load_env
from ark_core.lock import instance_lock
from ark_core.security import BearerAuthMiddleware, transport_security


def create_server(config: Config) -> MCPServer:
    mcp = MCPServer("ark")
    vault.register(mcp, config)
    index.register(mcp, config)
    writing.register(mcp, config)
    editing.register(mcp, config)
    links.register(mcp, config)
    rollback.register(mcp, config)
    memory.register(mcp, config)
    threads.register(mcp, config)
    context.register(mcp, config)
    return mcp


def serve(config: Config) -> None:
    if config.token is None:
        sys.exit(f"no ARK_TOKEN in {config.vault / '.env'}: run `ark init` first")
    app = create_server(config).streamable_http_app(
        transport_security=transport_security(config.allowed_hosts), host=config.host
    )
    app.add_middleware(BearerAuthMiddleware, token=config.token)
    load_env(config.vault / ".env")  # model API keys, read by LiteLLM under their standard names
    extract.preload(config)
    with instance_lock(config.vault, config.port):
        # Build the index only once this process owns the vault: a refused second Core must not touch `.ark/`.
        index.Index(config.vault).sync()
        uvicorn.run(app, host=config.host, port=config.port, log_level="info")
