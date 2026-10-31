"""Vault tools. Later tickets register their tools here too."""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core.config import Config
from ark_core.paths import PathGuardError, resolve_in_vault


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool()
    def read(path: str, range: tuple[int, int] | None = None) -> str:
        """Read a note. `range` is [start, end], 1-based and inclusive, in lines."""
        try:
            text = resolve_in_vault(config.vault, path).read_text(encoding="utf-8")
        except PathGuardError as e:
            raise ToolError(str(e)) from e
        except FileNotFoundError as e:
            raise ToolError(f"note not found: {path}") from e
        if range is None:
            return text
        start, end = range
        if not 1 <= start <= end:
            raise ToolError(f"invalid range {list(range)}: need 1 <= start <= end")
        return "".join(text.splitlines(keepends=True)[start - 1 : end])
