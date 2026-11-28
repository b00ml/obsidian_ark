"""Extension MCP servers behind Core's one endpoint.

An extension (ark-bili, ark-article) stays its own stdio process: it never imports ark_core and never
writes the vault. `ark serve` starts the ones named in `[core] extensions`, holds each one open for
the life of the service, lists their tools once, and publishes them next to Core's own, so a host
configures only `ark-core`. A call is forwarded to the child unchanged.

A faulty extension costs Core nothing. Each of these is reported by category on this endpoint and
in the local log, and Core keeps serving its own tools: an extension not configured, one Ark does
not know, a tool name already taken, a child that hangs or exits while starting, one that dies
later, and a call that fails.

When a child's connection breaks, the child is restarted once. Only a tool this registry declares
as `read` is replayed automatically - it writes nothing here or there, so a second attempt cannot
duplicate an effect. A `vault_write`, an `external_write`, or a tool nobody classified is never
replayed: the caller gets the break and is told to check the target before retrying.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from typing import Any

from mcp.client.stdio import StdioServerParameters
from mcp.types import CallToolResult, Tool

from ark_core import child_mcp, contract
from ark_core.child_mcp import ChildFailure, ChildMCP
from ark_core.config import Config

log = logging.getLogger("ark.extensions")

# extension name in ark.toml -> python module run with `-m`
KNOWN = {"ark-bili": "ark_bili", "ark-article": "ark_article"}

# The extension-side tools Core trusts, by the side effect each one has. A tool this map does
# not name is published as `external_write`: an unknown extension tool may act outside the
# vault, so it is never silently treated as a plain read.
EXTENSION_TOOLS = {
    "ark-bili": {
        # Reading upstream pages and subtitles writes nothing, here or there.
        "bili_meta": contract.READ,
        "bili_transcript": contract.READ,
        # Starting a transcription creates a stateful job on this machine: not a pure read,
        # never worth a silent replay.
        "bili_transcribe_start": contract.EXTERNAL_WRITE,
        "bili_transcribe_status": contract.READ,
    },
    "ark-article": {"article_fetch": contract.READ},
}
UNCLASSIFIED = contract.EXTERNAL_WRITE

#: What each extension's tool group can do, declared on the trusted side and published in
#: `_meta.ark.disclosure`. This is the only place a built-in extension's disclosure lives: the
#: agent reads it from the registry instead of keeping its own table of who does what.
EXTENSION_DISCLOSURE = {
    "ark-bili": contract.declaration(
        {
            "capability": "读取 B 站视频元信息与字幕、启动本地转写",
            "keywords": ["视频", "字幕", "转写"],
            "patterns": [r"\bBV[0-9A-Za-z]{10}\b"],
        }
    ),
    "ark-article": contract.declaration(
        {
            "capability": "抓取网页与公众号文章正文",
            "keywords": ["公众号", "文章", "网页"],
        }
    ),
}


def disclosure_of(extension: str) -> dict[str, Any] | None:
    """The group-level disclosure Core declares for `extension`, or None for one it does not know."""
    declared = EXTENSION_DISCLOSURE.get(extension)
    return None if declared is None else dict(declared)


def _env(name: str) -> dict[str, str]:
    """Only the extension's own `ARK_BILI_*`-style variables; model keys and ARK_TOKEN stay in Core."""
    prefix = name.upper().replace("-", "_") + "_"
    return {k: v for k, v in os.environ.items() if k.startswith(prefix)}


def side_effect_of(extension: str, tool: str) -> str:
    """What Core's registry says `tool` of `extension` may do; unknown tools are the unsafe default."""
    return EXTENSION_TOOLS.get(extension, {}).get(tool, UNCLASSIFIED)


def _params(name: str, module: str, config: Config) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", module, "--env-file", str(config.vault / ".env")],
        env=_env(name),
    )


class Extensions:
    """The extension children Core holds, and the tools they publish under Core's endpoint."""

    def __init__(self) -> None:
        self._children: dict[str, ChildMCP] = {}
        self._tools: dict[str, Tool] = {}
        self._owner: dict[str, str] = {}  # tool name -> extension name
        self._failures: dict[str, ChildFailure] = {}
        self._lock = asyncio.Lock()

    def tools(self) -> list[Tool]:
        return list(self._tools.values())

    def owns(self, tool: str) -> bool:
        return tool in self._owner

    def failures(self) -> dict[str, dict[str, str]]:
        """Each extension that is not serving, by category, for diagnostics such as `ark status`."""
        return {
            name: {"category": failure.category, "message": failure.message}
            for name, failure in self._failures.items()
        }

    async def start(self, stack, config: Config, taken: set[str]) -> None:
        """Start each configured extension and hold it open; `taken` are Core's own tool names.

        Cleanup is registered on `stack`, so stopping the service stops every child with it.
        """
        stack.push_async_callback(self.stop)
        for name in config.extensions:
            module = KNOWN.get(name)
            if module is None:
                failure = ChildFailure(
                    child_mcp.UNKNOWN,
                    f"{name} is not an extension Ark knows ({', '.join(sorted(KNOWN))}); "
                    "check the spelling in [core] extensions",
                )
                self._failures[name] = failure
                log.warning("unknown extension %r in [core] extensions (known: %s)", name, ", ".join(sorted(KNOWN)))
                continue
            child = ChildMCP(name, _params(name, module, config))
            try:
                listed = await child.start(timeout=config.extension_start_timeout_seconds)
            except ChildFailure as failure:
                self._failures[name] = failure
                log.warning("extension %s is not serving [%s]: %s | %s", name, failure.category, failure.message, failure.detail)
                continue
            self._children[name] = child
            published = []
            for tool in listed:
                if tool.name in taken or tool.name in self._owner:
                    other = "a Core tool" if tool.name in taken else self._owner[tool.name]
                    failure = ChildFailure(
                        child_mcp.CLASH,
                        f"{name} publishes {tool.name}, which {other} already provides; that tool was "
                        "skipped and the existing one still answers",
                    )
                    self._failures[f"{name}:{tool.name}"] = failure
                    log.warning("extension %s: tool %s clashes with %s, skipped", name, tool.name, other)
                    continue
                # Core's registry, not the child's own annotation, says what the tool may do, and
                # what its whole group is for.
                self._tools[tool.name] = tool.model_copy(
                    update={"meta": contract.contract(
                        side_effect_of(name, tool.name), f"ext:{name}", disclosure=disclosure_of(name))}
                )
                self._owner[tool.name] = name
                published.append(tool.name)
            self._failures.pop(name, None)
            log.info("extension %s started: %s (pid=%s)", name, ", ".join(published) or "no tools", child.pid)

    async def call(self, tool: str, arguments: dict[str, Any]) -> CallToolResult:
        """Forward a call; on a broken connection restart once, replaying only a trusted `read`."""
        name = self._owner[tool]
        child = self._children.get(name)
        if child is None:
            return child_mcp.failed_tool(
                tool,
                ChildFailure(child_mcp.UNAVAILABLE, f"{name} is not running; the local service log says why"),
            )
        try:
            return await child.call(tool, arguments)
        except ChildFailure as failure:
            if failure.category != child_mcp.CALL_FAILED:
                return child_mcp.failed_tool(tool, failure)
            log.warning("extension %s connection broke during %s: %s", name, tool, failure.detail)
            return await self._reconnect_and_maybe_replay(child, name, tool, arguments, failure)

    async def _reconnect_and_maybe_replay(
        self, child: ChildMCP, name: str, tool: str, arguments: dict[str, Any], failure: ChildFailure
    ) -> CallToolResult:
        """Restart the child once. Replay only a `read`: anything else may duplicate an effect."""
        async with self._lock:
            try:
                await child.restart(timeout=None)
            except ChildFailure as again:
                self._failures[name] = again
                log.warning("extension %s could not be restarted [%s]: %s", name, again.category, again.detail)
                return child_mcp.failed_tool(
                    tool,
                    ChildFailure(
                        again.category,
                        f"{name} stopped and could not be restarted, so {tool} did not run and was not "
                        "replayed; the local service log has the detail",
                        again.detail,
                    ),
                )
            self._failures.pop(name, None)
        if side_effect_of(name, tool) != contract.READ:
            log.warning("extension %s reconnected; %s was not replayed (side effect %s)", name, tool, side_effect_of(name, tool))
            return child_mcp.failed_tool(
                tool,
                ChildFailure(
                    child_mcp.CALL_FAILED,
                    f"the connection to {name} broke during {tool}, which may have had an effect; the "
                    "connection is restored but the call was NOT replayed. Verify the result at the "
                    "target before trying again",
                    failure.detail,
                ),
            )
        try:
            result = await child.call(tool, arguments)
        except ChildFailure as again:
            return child_mcp.failed_tool(
                tool,
                ChildFailure(
                    again.category,
                    f"{name} was restarted but {tool} failed again; it was retried once only. The local "
                    "service log has the detail",
                    again.detail,
                ),
            )
        log.info("extension %s reconnected; replayed read %s once", name, tool)
        return result

    async def stop(self) -> None:
        """Stop every extension child, so no process outlives the service."""
        for name, child in list(self._children.items()):
            try:
                await child.stop()
            except BaseException as e:  # one child's teardown must not strand the others
                log.warning("extension %s did not stop cleanly: %s", name, child_mcp.redact(e))
        self._children.clear()
