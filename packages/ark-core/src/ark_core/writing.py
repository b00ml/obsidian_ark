"""The `write` tool."""

from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core import contract
from ark_core.config import Config
from ark_core.history import commit_write
from ark_core.paths import PathGuardError


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool(meta=contract.contract(contract.VAULT_WRITE, contract.CORE))
    def write(
        path: str,
        content: str,
        mode: Literal["create", "overwrite", "append"],
        host: str = "unknown",
    ) -> str:
        """Create, overwrite or append to a note. One git commit per call.

        Prefer `patch` when only part of an existing note changes: `overwrite` replaces the whole
        body, so anything not repeated in `content` is lost. `create` refuses a note that already
        exists; read it first and choose `patch` or `overwrite` deliberately.
        """

        def check(target: Path) -> None:
            if mode == "create" and target.exists():
                raise ToolError(f"note already exists: {path}")
            unchanged = (
                not content
                if mode == "append"
                else mode == "overwrite" and target.is_file() and target.read_bytes() == content.encode("utf-8")
            )
            if unchanged:
                raise ToolError(f"nothing to change in {path}")

        def apply(target: Path) -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("a" if mode == "append" else "w", encoding="utf-8", newline="\n") as f:
                f.write(content)

        try:
            commit_write(config, host, "write", path, apply, check)
        except PathGuardError as e:
            raise ToolError(str(e)) from e
        return f"wrote {path}"
