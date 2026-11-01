"""Drive an MCP extension as a subprocess over stdio, like a host does."""

import asyncio
import threading
from contextlib import contextmanager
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

    @contextmanager
    def session(self):
        """Keep one extension process running for several calls (for state held in the process).

        Use as `with ext.session() as host:`; `host` has the same `call`, `tools` and
        `text` as the extension. The process is shut down when the block ends.
        """
        host = _Session(self)
        host.start()
        try:
            yield host
        finally:
            host.stop()

    @property
    def log_text(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace") if self.log.exists() else ""


class _Session:
    """One extension process behind a client that lives on its own event-loop thread."""

    def __init__(self, ext: StdioExtension):
        self._ext = ext
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._client: Client | None = None
        self._stop: asyncio.Event | None = None
        self._runner = None

    def start(self) -> None:
        self._thread.start()
        ready = asyncio.run_coroutine_threadsafe(self._open(), self._loop)
        ready.result(timeout=60)

    async def _open(self) -> None:
        opened = asyncio.get_running_loop().create_future()
        self._stop = asyncio.Event()

        async def hold() -> None:
            # The client's context must be entered and left by one task, so this task owns it.
            try:
                with self._ext.log.open("ab") as errlog:
                    async with self._ext._client(errlog) as client:
                        self._client = client
                        opened.set_result(None)
                        await self._stop.wait()
            except BaseException as e:
                if not opened.done():
                    opened.set_exception(e)
                else:
                    raise

        self._runner = asyncio.ensure_future(hold())
        await opened

    def stop(self) -> None:
        async def close() -> None:
            self._stop.set()
            await self._runner

        asyncio.run_coroutine_threadsafe(close(), self._loop).result(timeout=60)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=10)

    def _run(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(timeout=120)

    def call(self, tool: str, **arguments) -> CallToolResult:
        return self._run(self._client.call_tool(tool, arguments))

    def tools(self):
        async def run():
            return (await self._client.list_tools()).tools

        return self._run(run())

    def text(self, tool: str, **arguments) -> str:
        result = self.call(tool, **arguments)
        assert not result.is_error, result.content
        return result.content[0].text
