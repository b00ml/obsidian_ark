"""The `patch` and `set_props` tools: partial edits of an existing note."""

from collections.abc import Callable
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core.config import Config
from ark_core.history import commit_write
from ark_core.paths import PathGuardError


def _edit(config: Config, host: str, tool: str, path: str, transform: Callable[[str], str]) -> None:
    """Run `transform` over an existing note's text and commit the result.

    The new text is computed in `check`, so a failed transform refuses the call before
    any snapshot or write happens.
    """
    new_text = ""

    def check(target: Path) -> None:
        nonlocal new_text
        if not target.is_file():
            raise ToolError(f"note not found: {path}")
        with target.open(encoding="utf-8", newline="") as f:
            old_text = f.read()
        new_text = transform(old_text)
        if new_text == old_text:
            raise ToolError(f"nothing to change in {path}")

    def apply(target: Path) -> None:
        with target.open("w", encoding="utf-8", newline="") as f:
            f.write(new_text)

    try:
        commit_write(config, host, tool, path, apply, check)
    except PathGuardError as e:
        raise ToolError(str(e)) from e


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool()
    def patch(
        path: str,
        find: str,
        replace: str,
        host: str = "unknown",
    ) -> str:
        """Replace the one occurrence of `find` in a note with `replace`. One git commit per call."""

        def transform(text: str) -> str:
            if not find:
                raise ToolError("find must not be empty")
            count = text.count(find)
            if count == 0:
                raise ToolError(f"find text not found in {path}")
            if count > 1:
                raise ToolError(f"find text matches {count} times in {path}; make it unique")
            return text.replace(find, replace)

        _edit(config, host, "patch", path, transform)
        return f"patched {path}"
