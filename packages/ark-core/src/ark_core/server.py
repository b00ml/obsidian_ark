"""The MCP server app. Tools are registered by `create_server`."""

import asyncio
import os
import sys
import threading
import time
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
    ServerRuntime(config).run()


class _ReadyServer(uvicorn.Server):
    """A uvicorn server that flips a `threading.Event` once its sockets are listening.

    `startup()` runs after the lifespan started, so the event doubles as "the whole
    assembly - extensions, plugins, external MCP - is up": the exit stack that starts them
    is awaited before `serve()` reaches `startup()`.
    """

    def __init__(self, config, ready: threading.Event):
        super().__init__(config)
        self._ready_signal = ready

    async def startup(self, sockets=None):
        await super().startup(sockets)
        if self.started:
            self._ready_signal.set()


class ServerRuntime:
    """The `ark serve` assembly and lifecycle, shared by the CLI and the in-process tests.

    One runtime owns exactly what the CLI has always built: `create_server`, the Streamable
    HTTP app with the `/v1` mount, the Bearer/CORS/RequestSecurity middlewares, the vault's
    instance lock, and the `AsyncExitStack` that starts and stops extensions, external MCP
    servers and the plugin host.

    The CLI calls `run()` and serves in the foreground, unchanged. Tests call `start()` to
    run the same assembly on a background-thread event loop, `wait_ready()` for a
    deterministic "listening" signal, `stop()` for a graceful shutdown (the full exit-stack
    teardown, then the lock and the port released), and `restart()` to exercise the real
    stop/start recovery path. Around a background lifetime the process environment is
    snapshotted and restored (`load_env` writes the vault's `.env` into `os.environ`), and
    the vault's unfinished `history._operations` records are dropped, so sequential
    in-process servers inside one test process never leak into each other.

    `clock` injects the scheduler's external wall-clock boundary. It is a callable that
    also provides `sleep(delay)`, so production scheduling and tests use the same scheduler
    implementation; the production CLI leaves it unset and behavior stays exactly as before.
    """

    def __init__(self, config: Config, *, clock=None):
        self.config = config
        self.clock = clock
        self._lock = None  # the held instance_lock context manager, or None
        self._server = None
        self._app = None
        self._plugin_host = None
        self._session_manager = None
        self._jobs = None
        self._thread: threading.Thread | None = None
        self._uvicorn: uvicorn.Server | None = None
        self._ready = threading.Event()
        self._failure: BaseException | None = None
        self._saved_environ: dict[str, str] | None = None

    # -- foreground lifecycle (the CLI path) -----------------------------------

    def run(self) -> None:
        """Serve in the foreground until interrupted, exactly as `ark serve` always has."""
        with instance_lock(self.config.vault, self.config.port):
            # Recovery commits and removes old operation records. Only the vault owner can
            # tell that these records are from a previous process, not still-active work.
            self._assemble()
            asyncio.run(self._serve(uvicorn.Server(self._uvicorn_config())))

    # -- background lifecycle (in-process tests) -------------------------------

    def start(self) -> None:
        """Assemble and serve on a background-thread event loop; returns immediately."""
        if self._thread is not None:
            raise RuntimeError("this runtime is already running; call restart() instead")
        self._saved_environ = dict(os.environ)
        lock = instance_lock(self.config.vault, self.config.port)
        lock.__enter__()
        self._lock = lock
        self._ready.clear()
        self._failure = None
        try:
            self._assemble()
            # Install the shutdown handle before the background lifetime begins.
            server = self._uvicorn = _ReadyServer(self._uvicorn_config(), self._ready)
            self._thread = threading.Thread(
                target=self._thread_main, args=(server,), name="ark-serve", daemon=True
            )
            self._thread.start()
        except BaseException:
            self._thread = self._uvicorn = None
            self._release_lock()
            self._restore_environ()
            raise

    def wait_ready(self, timeout: float = 30.0) -> None:
        """Block until the sockets are listening; raise when startup failed or timed out."""
        deadline = time.monotonic() + timeout
        while not self._ready.wait(0.05):
            if self._failure is not None:
                raise RuntimeError(f"ark serve failed to start: {self._failure}") from self._failure
            if time.monotonic() > deadline:
                raise TimeoutError(
                    f"ark serve did not listen on {self.config.host}:{self.config.port} within {timeout}s"
                )

    def stop(self) -> None:
        """Shut down gracefully: full exit-stack teardown, then lock and port released."""
        thread, server = self._thread, self._uvicorn
        if thread is None:
            return
        assert server is not None
        server.should_exit = True
        thread.join(timeout=30)
        if thread.is_alive():
            # Stop waiting for long-lived connections. The runtime exit stack still unwinds.
            server.force_exit = True
            thread.join(timeout=10)
        if thread.is_alive():
            # The running thread still owns the lock and process environment.
            raise RuntimeError("ark serve did not stop within 40s; its serving thread is still running")
        self._thread = self._uvicorn = None
        history.forget_vault_operations(self.config.vault)
        self._release_lock()
        self._restore_environ()

    def restart(self) -> None:
        """Stop, then start again on the same vault - the real stop/start recovery path."""
        self.stop()
        self.start()

    # -- shared internals ------------------------------------------------------

    def _assemble(self) -> None:
        """Everything `ark serve` does before the event loop, under the instance lock."""
        server = create_server(self.config)
        security_settings = transport_security(self.config.allowed_hosts)
        app = server.streamable_http_app(transport_security=security_settings, host=self.config.host)

        # Deterministic panels and plugin routes do not require a chat model.
        plugin_host = None
        session_manager = None
        jobs = None
        try:
            from ark_agent.jobs import JobEngine
            from ark_agent.run_log import RunLog
            from ark_agent.sessions import SessionManager
            from ark_agent.usage import UsageTracker
            from ark_agent.v1 import create_router
            from ark_agent.plugins import PluginHost

            usage_tracker = UsageTracker(self.config.vault)
            # One run log for the whole service, like `usage_tracker`: its lock is what makes
            # concurrent appenders to `.ark/agent-runs.jsonl` whole lines. Two jobs may run at
            # once by design (ADR 0007), so a per-Agent `RunLog` would mean two locks over one
            # file - the interleaving a per-instance lock cannot prevent.
            run_log = RunLog(self.config.vault)
            session_manager = SessionManager(
                self.config, self.config.vault, timeout_minutes=30, usage_tracker=usage_tracker,
                run_log=run_log, core_server=server,
            )
            from fastapi import FastAPI

            v1_app = FastAPI()
            v1_app.include_router(create_router(self.config, session_manager, usage_tracker))
            # One engine for the whole service (ADR 0007): `ctx.jobs` submits into it, and
            # `/v1/jobs` reads the same records off disk. Built before the plugin host, because
            # every plugin's context holds a view onto it.
            jobs = JobEngine(
                self.config,
                core_server=server,
                usage_tracker=usage_tracker,
                run_log=run_log,
                external_mcp=session_manager.external_mcp,
            )
            # A job left `queued`/`running` by a previous process is `interrupted` from now on.
            # This runs after `create_server`'s `recover_incomplete_operations`, so the killed
            # run's partial writes are already one "Incomplete turn" commit when the record
            # says the run was cut short - the record never disagrees with the worktree.
            jobs.recover()
            plugin_host = PluginHost(server, usage_tracker, server.context_sources, clock=self.clock, jobs=jobs)
            v1_app.include_router(plugin_host.router())
            app.mount("/", v1_app)  # the router already carries the /v1 prefix
        except ImportError:
            # ark-agent not installed, /v1/* will 404
            pass

        # Middleware order: last added = outermost, so BearerAuth runs before CORS
        # We want CORS to handle OPTIONS preflight BEFORE bearer auth checks
        app.add_middleware(BearerAuthMiddleware, token=self.config.token)
        app.add_middleware(CORSMiddleware, allowed_origins=security_settings.allowed_origins)
        app.add_middleware(RequestSecurityMiddleware, settings=security_settings)
        load_env(self.config.vault / ".env")  # model API keys, read by LiteLLM under their standard names
        extract.preload(self.config)
        index.Index(self.config.vault, self.config.ai_exclude).sync()
        self._server, self._app = server, app
        self._plugin_host, self._session_manager = plugin_host, session_manager
        self._jobs = jobs

    async def _start_lifecycle(self, stack: AsyncExitStack) -> None:
        """Start what must stop with the service, registered on `stack`."""
        taken = {tool.name for tool in await MCPServer.list_tools(self._server)}
        await self._server.extensions.start(stack, self.config, taken)
        if self._session_manager is not None:
            # External mcp.json servers live as long as the service, and stop with it. Starting
            # them here (not on first use) means a broken one is reported before the first turn.
            stack.push_async_callback(self._session_manager.close)
            await self._session_manager.connect_external()
        if self._plugin_host is not None:
            stack.push_async_callback(self._plugin_host.stop)
            await self._plugin_host.start()
            # After the plugins loaded, so their durable finish handlers are registered and a
            # job interrupted by the previous process is reported to whoever now owns it.
            if self._jobs is not None:
                await self._jobs.start()
            self._plugin_host.report_startup()

    def _uvicorn_config(self) -> uvicorn.Config:
        return uvicorn.Config(self._app, host=self.config.host, port=self.config.port, log_level="info")

    async def _serve(self, server: uvicorn.Server) -> None:
        async with AsyncExitStack() as stack:
            await self._start_lifecycle(stack)
            if not server.should_exit:
                await server.serve()

    def _thread_main(self, server: uvicorn.Server) -> None:
        try:
            # Match the foreground runner: cancel pending tasks and join the executor
            # before closing the loop and restoring the process environment.
            asyncio.run(self._serve(server))
        except BaseException as e:  # startup failures surface through wait_ready()
            self._failure = e

    def _release_lock(self) -> None:
        lock, self._lock = self._lock, None
        if lock is not None:
            lock.__exit__(None, None, None)

    def _restore_environ(self) -> None:
        saved, self._saved_environ = self._saved_environ, None
        if saved is not None:
            os.environ.clear()
            os.environ.update(saved)
