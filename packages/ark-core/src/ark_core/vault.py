"""Vault tools. Later tickets register their tools here too."""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from ark_core import contract
from ark_core.config import Config
from ark_core.history import content_hash
from ark_core.paths import PathGuardError, resolve_in_vault


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def read(path: str, range: tuple[int, int] | None = None) -> CallToolResult:
        """Read a note. `range` is [start, end], 1-based and inclusive, in lines.

        The text is the note exactly as stored, with nothing added. `_meta` carries `path`,
        `total_lines` and `shown_range`, so the whole file can be navigated in more than one
        call; read again with `range` to see a part, or with no `range` for all of it.

        `_meta.content_hash` is the SHA-256 of the whole file's raw bytes, whatever `range`
        showed. Pass it back as `expected_hash` to `patch`, `write` or `set_props` to have that
        write refused instead of applied if the note changed in between.
        """
        try:
            target = resolve_in_vault(config.vault, path)
            text = target.read_text(encoding="utf-8")
        except PathGuardError as e:
            raise ToolError(str(e)) from e
        except FileNotFoundError as e:
            raise ToolError(f"note not found: {path}") from e
        rel = target.relative_to(config.vault.resolve()).as_posix()
        lines = text.splitlines(keepends=True)
        total = len(lines)
        if range is None:
            start, end = 1, max(total, 1)
            shown = text
            shown_range = [1, total] if total else [1, 0]
        else:
            start, end = range
            if not 1 <= start <= end:
                raise ToolError(
                    f"invalid range {list(range)}: need 1 <= start <= end; "
                    f"this note has {total} line(s), so pass range=[{start if start >= 1 else 1}, ...] "
                    f"with an end of at most {max(total, 1)}"
                )
            shown = "".join(lines[start - 1 : end])
            shown_range = [start, min(end, total)] if start <= total else [start, start - 1]
        return CallToolResult(
            content=[TextContent(type="text", text=shown)],
            meta={
                "path": path,
                "total_lines": total,
                "shown_range": shown_range,
                "content_hash": content_hash(config.vault, rel),
            },
        )
