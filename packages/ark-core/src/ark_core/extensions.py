"""Extension MCP servers behind Core's one endpoint.

An extension (ark-bili, ark-article) stays its own stdio process: it never imports ark_core and never
writes the vault. `ark serve` starts the ones named in `[core] extensions`, lists their tools once, and
publishes them next to Core's own, so a host configures only `ark-core`. A call is forwarded to the child
unchanged. An extension that cannot start is skipped with a warning; Core still serves.
"""

import logging
import os
import sys
from contextlib import AsyncExitStack
from typing import Any

import anyio
from mcp import Client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import CallToolResult, TextContent, Tool

from ark_core import contract
from ark_core.config import Config

log = logging.getLogger("ark.extensions")

# extension name in ark.toml -> python module run with `-m`
KNOWN = {"ark-bili": "ark_bili", "ark-article": "ark_article"}
START_TIMEOUT_SECONDS = 60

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


def _env(name: str) -> dict[str, str]:
    """Only the extension's own `ARK_BILI_*`-style variables; model keys and ARK_TOKEN stay in Core."""
    prefix = name.upper().replace("-", "_") + "_"
    return {k: v for k, v in os.environ.items() if k.startswith(prefix)}


class Extensions:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._owner: dict[str, Client] = {}

    def tools(self) -> list[Tool]:
        return list(self._tools.values())

    def owns(self, tool: str) -> bool:
        return tool in self._owner

    async def call(self, tool: str, arguments: dict[str, Any]) -> CallToolResult:
        try:
            return await self._owner[tool].call_tool(tool, arguments)
        except Exception as e:  # a dead child must not take Core's request loop with it
            log.warning("extension tool %s failed: %s", tool, e)
            return CallToolResult(content=[TextContent(type="text", text=f"extension error: {e}")], is_error=True)

    async def start(self, stack: AsyncExitStack, config: Config, taken: set[str]) -> None:
        """Start each configured extension inside `stack`; `taken` are Core's own tool names."""
        for name in config.extensions:
            module = KNOWN.get(name)
            if module is None:
                log.warning("unknown extension %r in [core] extensions (known: %s)", name, ", ".join(KNOWN))
                continue
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", module, "--env-file", str(config.vault / ".env")],
                env=_env(name),
            )
            try:
                client = await stack.enter_async_context(Client(stdio_client(params, errlog=sys.stderr)))
                with anyio.fail_after(START_TIMEOUT_SECONDS):  # not around the enter: its task group outlives this scope
                    listed = (await client.list_tools()).tools
            except Exception as e:
                log.warning("extension %s did not start, its tools are unavailable: %s", name, e)
                continue
            for tool in listed:
                if tool.name in taken or tool.name in self._owner:
                    log.warning("extension %s: tool %s clashes with another tool, skipped", name, tool.name)
                    continue
                # Core's registry, not the child's own annotation, says what the tool may do.
                side_effect = EXTENSION_TOOLS.get(name, {}).get(tool.name, UNCLASSIFIED)
                self._tools[tool.name] = tool.model_copy(
                    update={"meta": contract.contract(side_effect, f"ext:{name}")}
                )
                self._owner[tool.name] = client
            log.info("extension %s started: %s", name, ", ".join(t.name for t in listed))
