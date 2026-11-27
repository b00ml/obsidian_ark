"""A stdio MCP child held open by one keeper task, with failures that carry a stable category.

Both kinds of child Ark starts - a collect extension behind `/mcp`, and a user's own server from
`mcp.json` - need the same four things, and each is easy to get wrong once, let alone twice:

- **The connection outlives the request.** An `AsyncExitStack` per turn tears the child down between
  rounds, so a turn that paused on a confirmation card comes back to a different process (or none,
  losing whatever state the child held).
- **One task enters and leaves it.** An MCP `Client` is an anyio cancel scope; calling `__aexit__`
  from whichever task finished the turn raises "Attempted to exit cancel scope in a different task
  than it was entered in". So the `async with` runs in a dedicated keeper task and every caller only
  sends messages through it.
- **A dead child is noticed, and reconnecting is the owner's decision.** `call` reports the break;
  `restart` is a separate, explicit act. Whether a broken call may be replayed depends on what the
  tool does, which only the owner knows.
- **What the caller sees is a category and a next step.** No command line, no absolute local path,
  no credential. The raw text goes to the log (`detail`).
"""

import asyncio
import logging
import re
from typing import Any

from mcp import Client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import CallToolResult, Tool

log = logging.getLogger("ark.child")

# Stable failure categories, shared by every child Ark starts. A caller may branch on these; the
# wording of `message` may change, the token may not.
NOT_CONFIGURED = "not_configured"  # nothing is configured to run (an empty list, or no mcp.json)
CONFIG = "config"  # configured, but the entry cannot be used (bad JSON, undefined variable)
UNKNOWN = "unknown"  # the named extension is not one Ark knows
CLASH = "clash"  # the child publishes a tool name that is already taken
TIMEOUT = "timeout"  # the child did not answer within the start budget
EXITED = "exited"  # the child exited: while starting, or later
UNAVAILABLE = "unavailable"  # the child is not connected, so the tool cannot run
CALL_FAILED = "call_failed"  # the call failed: the connection broke, or the tool raised
TOOL_ERROR = "tool_error"  # the child ran the tool and the tool reported a failure
CATEGORIES = (NOT_CONFIGURED, CONFIG, UNKNOWN, CLASH, TIMEOUT, EXITED, UNAVAILABLE, CALL_FAILED, TOOL_ERROR)

# A child whose handshake never finishes is not waiting on anything Ark controls, so a stop that
# cannot hand it back within this grace is cancelled instead.
STOP_GRACE_SECONDS = 5.0


class ChildFailure(Exception):
    """A child fault a caller can act on: a stable `category`, and text safe to show.

    `detail` is the raw exception text and belongs in the log only - it may name a local path, a
    command line or a credential.
    """

    def __init__(self, category: str, message: str, detail: str = ""):
        super().__init__(message)
        self.category = category
        self.message = message
        self.detail = detail

    def __str__(self) -> str:
        return f"{self.category}: {self.message}"


# What must never reach a caller: an absolute local path, a credential-shaped token, and a launch
# command line. Each is replaced in place rather than dropped with the surrounding sentence - a
# child's own words are usually the most useful thing it has ("the video has no subtitles", "the
# optional dependency is not installed"), so what disappears is the machine-specific part only.
_WINDOWS_PATH = re.compile(r"[A-Za-z]:\\[^\s\"'<>|]*")
_POSIX_PATH = re.compile(r"(?<![\w.:/])/(?:[\w.@+-]+/)+[\w.@+-]*")
_CREDENTIAL = re.compile(
    r"(?i)\b(?:sk|pk|ghp|gho|xox[baprs]|AKIA)[-_A-Za-z0-9]{6,}"
    r"|\b(?:token|secret|password|api[_-]?key|authorization)\b\s*[=:]\s*\S+"
)
# An interpreter, an optional `-m <module>`, and any flags it was given: how Ark launched the child,
# which is this machine's business and not the caller's. It stops before a path (already replaced).
_COMMAND = re.compile(
    r"(?i)(?<![\w./\\-])(?:pythonw?|py|uv|node|npx|deno|bun)(?:\.exe)?"
    r"(?:\s+-m\s+[\w.]+)?(?:\s+--?[A-Za-z][\w-]*)*"
)
MAX_SHOWN = 300


def redact(text: str) -> str:
    """`text` with local paths, credentials and command lines replaced, so it is safe to show."""
    cleaned = _WINDOWS_PATH.sub("<local path>", str(text))
    cleaned = _POSIX_PATH.sub("<local path>", cleaned)
    cleaned = _CREDENTIAL.sub("<credential>", cleaned)
    cleaned = _COMMAND.sub("<command>", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > MAX_SHOWN:
        cleaned = cleaned[:MAX_SHOWN].rstrip() + "…"
    return cleaned


def safe_excerpt(text: str) -> str | None:
    """`text` redacted, or None if a leak survives redaction.

    Redaction is a substitution, so it preserves what a model needs to fix a request. The None path
    is a net, not the mechanism: it catches a shape the patterns above do not know yet, and costs
    the caller the child's wording rather than leaking this machine.
    """
    cleaned = redact(text)
    if not cleaned:
        return None
    for leak in (_WINDOWS_PATH, _POSIX_PATH, _CREDENTIAL, _COMMAND):
        if leak.search(cleaned):
            return None
    return cleaned


def failed_tool(tool: str, failure: ChildFailure) -> CallToolResult:
    """A tool result that says what happened and what to do next, without the raw detail."""
    from mcp.types import TextContent

    return CallToolResult(
        content=[TextContent(type="text", text=f"{tool} failed [{failure.category}]: {failure.message}")],
        is_error=True,
    )


class ChildMCP:
    """One stdio MCP server process, held open until `stop()`.

    `start()` returns when the handshake finished; `tools` then holds what the child publishes and
    `call()` may be used from any task. A child that dies is reported by `alive`; `restart()` is the
    only way back, so replaying a broken call stays a decision rather than a side effect.
    """

    def __init__(self, name: str, params: StdioServerParameters, *, errlog=None):
        self.name = name
        self.params = params
        self.errlog = errlog
        self.tools: list[Tool] = []
        self.pid: int | None = None
        self._client: Client | None = None
        self._keeper: asyncio.Task | None = None
        self._ready: asyncio.Event | None = None
        self._stop: asyncio.Event | None = None
        self._entered = False
        self._dead = False
        self._died: BaseException | None = None

    @property
    def alive(self) -> bool:
        """Whether the child is connected right now. One that died leaves this False."""
        return self._entered and not self._dead and self._client is not None

    async def start(self, *, timeout: float | None = None) -> list[Tool]:
        """Spawn the child and list its tools; raises `ChildFailure` instead of hanging or guessing."""
        self._dead = False
        self._died = None
        self._ready = asyncio.Event()
        self._stop = asyncio.Event()
        self._keeper = asyncio.create_task(self._hold())
        try:
            if timeout is None:
                await self._ready.wait()
            else:
                await asyncio.wait_for(self._ready.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            await self.stop()
            raise ChildFailure(
                TIMEOUT,
                f"{self.name} did not answer within {timeout:g}s, so its tools are unavailable; "
                "make it start faster or raise [core] extension_start_timeout_seconds",
                "start timed out",
            ) from None
        except asyncio.CancelledError:
            await self.stop()
            raise
        if not self.alive:
            detail = f"{type(self._died).__name__}: {redact(self._died)}" if self._died else "exited before ready"
            await self.stop()
            raise ChildFailure(
                EXITED,
                f"{self.name} exited while starting, so its tools are unavailable; "
                "check its configuration and the local service log",
                detail,
            )
        return list(self.tools)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid, keeps child identity visible
        state = "alive" if self.alive else "stopped"
        return f"ChildMCP({self.name!r}, {state}, pid={self.pid})"

    async def _hold(self) -> None:
        """Own the client's context for the child's whole life, in this one task."""
        ready, stop = self._ready, self._stop
        assert ready is not None and stop is not None
        try:
            kwargs = {"errlog": self.errlog} if self.errlog is not None else {}
            async with Client(stdio_client(self.params, **kwargs)) as client:
                self._client = client
                self._entered = True
                self.pid = self._child_pid(client)
                try:
                    self.tools = list((await client.list_tools()).tools)
                except BaseException as e:  # listing is part of starting: report, do not hold
                    self._died, self._dead = e, True
                    return
                ready.set()
                await stop.wait()
        except BaseException as e:  # a child that dies must not take another task with it
            self._died, self._dead = e, True
        finally:
            self._entered = False
            self._client = None
            ready.set()

    @staticmethod
    def _child_pid(client: Client) -> int | None:
        """The child's pid, when the transport exposes it (used to prove a connection was reused)."""
        session = getattr(client, "_session", None)
        for obj in (session, getattr(session, "_transport", None), client):
            pid = getattr(obj, "pid", None)
            if isinstance(pid, int):
                return pid
        return None

    async def call(self, tool: str, arguments: dict[str, Any]) -> CallToolResult:
        """Forward one call.

        A protocol-level break raises `ChildFailure(call_failed)` and marks the child dead: the
        caller decides whether to restart, and whether replaying is safe. An error the *tool*
        reports comes back as an ordinary error result with its text redacted.
        """
        if not self.alive:
            raise ChildFailure(
                UNAVAILABLE,
                f"{self.name} is not connected, so {tool} cannot run; restart the service or fix its "
                "configuration, then try again",
                redact(self._died or "not connected"),
            )
        try:
            result = await self._client.call_tool(tool, arguments)
        except asyncio.CancelledError:
            raise
        except BaseException as e:
            self._died, self._dead = e, True
            raise ChildFailure(
                CALL_FAILED,
                f"the connection to {self.name} broke during {tool}; nothing was retried. The local "
                "service log has the detail",
                f"{type(e).__name__}: {redact(e)}",
            ) from e
        if getattr(result, "is_error", False):
            # The tool ran and reported a failure: a fact about the request, not the connection. Its
            # own words may help a model fix the request, so they travel only when they carry no
            # local path, command line or credential; otherwise just the category does.
            detail = _redacted_text(result)
            log.warning("%s: %s failed: %s", self.name, tool, detail)
            excerpt = safe_excerpt(detail)
            said = f"{self.name} reported: {excerpt}. " if excerpt else ""
            return failed_tool(
                tool,
                ChildFailure(
                    TOOL_ERROR,
                    f"{said}Nothing was changed; check the arguments, then try again. "
                    "The local service log has the detail",
                    detail,
                ),
            )
        return result

    async def restart(self, *, timeout: float | None = None) -> list[Tool]:
        """Stop the current child and start a fresh one; `start`'s failures can still be raised."""
        await self.stop()
        return await self.start(timeout=timeout)

    async def stop(self) -> None:
        """Shut the child down, in the keeper task that owns it, and release the process.

        A child stuck in its handshake is not waiting on the stop flag, so a keeper that does not
        finish within `STOP_GRACE_SECONDS` is cancelled - the transport's own shield then closes the
        pipes and ends the process tree.
        """
        keeper, self._keeper = self._keeper, None
        if keeper is None:
            return
        if self._stop is not None:
            self._stop.set()
        try:
            await asyncio.wait_for(asyncio.shield(keeper), timeout=STOP_GRACE_SECONDS)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            keeper.cancel()
            try:
                await keeper
            except BaseException:  # the teardown already ran, or the child was gone
                pass
        except BaseException:  # a child that already died has nothing left to stop
            pass
        self._entered = False
        self._client = None


def _redacted_text(result: CallToolResult) -> str:
    """Every text part of `result`, joined and scrubbed."""
    return " | ".join(redact(item.text) for item in result.content if isinstance(getattr(item, "text", None), str))
