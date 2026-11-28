"""The MCP server app. Tools are registered by `create_server`."""

import asyncio
import sys
from contextlib import AsyncExitStack
from contextvars import ContextVar
from typing import Any

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecurityMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from ark_core import context, editing, extract, history, index, links, memory, rollback, threads, vault, writing
from ark_core.config import Config
from ark_core.extensions import Extensions
from ark_core.init import load_env
from ark_core.lock import instance_lock
from ark_core.security import BearerAuthMiddleware, transport_security


_trusted_inprocess: ContextVar[bool] = ContextVar("ark_trusted_inprocess", default=False)


class ArkServer(MCPServer):
    """Core's tools plus the tools of the extensions it started (see `ark_core.extensions`)."""

    extensions: Extensions
    config: Config
    context_sources: context.ContextSources

    async def list_tools(self):
        return [*await super().list_tools(), *self.extensions.tools()]

    async def call_tool(self, name: str, arguments: dict[str, Any], context=None):
        # Metadata carries ownership only inside a server runner we created. A
        # client's ContextVar cannot cross the MCP streams; bind it here instead.
        op_id = session_id = None
        if _trusted_inprocess.get() and context is not None:
            meta = context.request_context.meta
            if meta:
                value = meta.get("ark/operation")
                if isinstance(value, str):
                    op_id = value
                value = meta.get("ark/session")
                if isinstance(value, str):
                    session_id = value
        with history.operation_scope(self.config.vault, op_id, session=session_id):
            if self.extensions.owns(name):
                return await self.extensions.call(name, arguments)
            return await super().call_tool(name, arguments, context)

    async def run_inprocess(self, read_stream, write_stream, init_options):
        """Mark only this memory-transport server task as trusted."""
        token = _trusted_inprocess.set(True)
        try:
            await self._lowlevel_server.run(read_stream, write_stream, init_options)
        finally:
            _trusted_inprocess.reset(token)


class CORSMiddleware(BaseHTTPMiddleware):
    """Handle CORS preflight for allowed origins before Bearer auth."""

    # The MCP Streamable HTTP client sends `mcp-session-id` on every request after initialize and
    # `mcp-protocol-version` once the handshake settles, so a browser renderer (Obsidian) lists
    # each of them in the preflight's Access-Control-Request-Headers. A header missing here fails
    # the preflight, and the plugin sees a connection it cannot make at all.
    ALLOWED_HEADERS = "authorization, content-type, mcp-session-id, mcp-protocol-version, last-event-id"
    EXPOSED_HEADERS = "mcp-session-id"

    def __init__(self, app, allowed_origins: list[str]):
        super().__init__(app)
        self.allowed_origins = allowed_origins

    def _origin_allowed(self, origin: str) -> bool:
        """Check if origin matches any allowed pattern (supports :* wildcards)."""
        for pattern in self.allowed_origins:
            if pattern == origin:
                return True
            # Handle :* wildcard for ports
            if pattern.endswith(":*"):
                prefix = pattern[:-2]  # Remove :*
                if origin.startswith(prefix) and (origin == prefix or origin[len(prefix)] == ":"):
                    return True
        return False

    async def dispatch(self, request, call_next):
        origin = request.headers.get("origin", "")

        # Handle OPTIONS preflight
        if request.method == "OPTIONS" and self._origin_allowed(origin):
            return Response(
                status_code=200,
                headers={
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Methods": "GET, POST, PATCH, PUT, DELETE, OPTIONS",
                    "Access-Control-Allow-Headers": self.ALLOWED_HEADERS,
                    "Access-Control-Expose-Headers": self.EXPOSED_HEADERS,
                    "Access-Control-Max-Age": "3600",
                },
            )

        # Pass through non-preflight requests
        response = await call_next(request)

        # Add CORS headers to actual responses for allowed origins
        if self._origin_allowed(origin):
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Expose-Headers"] = self.EXPOSED_HEADERS

        return response


class RequestSecurityMiddleware(BaseHTTPMiddleware):
    """Apply the SDK's Host/Origin rules to every service route, including assets."""

    def __init__(self, app, settings):
        super().__init__(app)
        self.security = TransportSecurityMiddleware(settings)

    async def dispatch(self, request, call_next):
        rejected = await self.security.validate_request(request)
        return rejected if rejected is not None else await call_next(request)


def create_server(config: Config, *, recover: bool = True) -> ArkServer:
    # Recover incomplete operations from previous sessions. In-process connections made while
    # `ark serve` runs skip this: their operations may be open (a turn paused for confirmation).
    if recover:
        from ark_core.history import recover_incomplete_operations
        recover_incomplete_operations(config.vault)

    mcp = ArkServer("ark")
    mcp.config = config
    mcp.extensions = Extensions()
    mcp.context_sources = context.ContextSources()
    vault.register(mcp, config)
    index.register(mcp, config)
    writing.register(mcp, config)
    editing.register(mcp, config)
    links.register(mcp, config)
    rollback.register(mcp, config)
    memory.register(mcp, config)
    threads.register(mcp, config, mcp.context_sources)
    context.register(mcp, config)
    return mcp


def serve(config: Config) -> None:
    if config.token is None:
        sys.exit(f"no ARK_TOKEN in {config.vault / '.env'}: run `ark init` first")
    # Recovery commits and removes old operation records. Only the vault owner can
    # tell that these records are from a previous process, not still-active work.
    with instance_lock(config.vault, config.port):
        _serve_locked(config)


def _serve_locked(config: Config) -> None:
    server = create_server(config)
    security_settings = transport_security(config.allowed_hosts)
    app = server.streamable_http_app(transport_security=security_settings, host=config.host)

    # Deterministic panels and plugin routes do not require a chat model.
    plugin_host = None
    session_manager = None
    try:
        from ark_agent.sessions import SessionManager
        from ark_agent.usage import UsageTracker
        from ark_agent.v1 import create_router
        from ark_agent.plugins import PluginHost

        usage_tracker = UsageTracker(config.vault)
        session_manager = SessionManager(
            config, config.vault, timeout_minutes=30, usage_tracker=usage_tracker, core_server=server
        )
        from fastapi import FastAPI

        v1_app = FastAPI()
        v1_app.include_router(create_router(config, session_manager, usage_tracker))
        plugin_host = PluginHost(server, usage_tracker, server.context_sources)
        v1_app.include_router(plugin_host.router())
        app.mount("/", v1_app)  # the router already carries the /v1 prefix
    except ImportError:
        # ark-agent not installed, /v1/* will 404
        pass

    # Middleware order: last added = outermost, so BearerAuth runs before CORS
    # We want CORS to handle OPTIONS preflight BEFORE bearer auth checks
    app.add_middleware(BearerAuthMiddleware, token=config.token)
    app.add_middleware(CORSMiddleware, allowed_origins=security_settings.allowed_origins)
    app.add_middleware(RequestSecurityMiddleware, settings=security_settings)
    load_env(config.vault / ".env")  # model API keys, read by LiteLLM under their standard names
    extract.preload(config)
    index.Index(config.vault, config.ai_exclude).sync()
    asyncio.run(_run(server, app, config, plugin_host, session_manager))


async def _run(server: ArkServer, app, config: Config, plugin_host=None, session_manager=None) -> None:
    async with AsyncExitStack() as stack:
        taken = {tool.name for tool in await MCPServer.list_tools(server)}
        await server.extensions.start(stack, config, taken)
        if session_manager is not None:
            # External mcp.json servers live as long as the service, and stop with it. Starting
            # them here (not on first use) means a broken one is reported before the first turn.
            stack.push_async_callback(session_manager.close)
            await session_manager.connect_external()
        if plugin_host is not None:
            stack.push_async_callback(plugin_host.stop)
            await plugin_host.start()
            plugin_host.report_startup()
        await uvicorn.Server(uvicorn.Config(app, host=config.host, port=config.port, log_level="info")).serve()
