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
        expected_hash: str | None = None,
        host: str = "unknown",
    ) -> str:
        """Create, overwrite or append to a note. One git commit per call.

        Prefer `patch` when only part of an existing note changes: `overwrite` replaces the whole
        body, so anything not repeated in `content` is lost. `create` refuses a note that already
        exists; read it first and choose `patch` or `overwrite` deliberately.

        Pass the `content_hash` from your last `read` as `expected_hash` on `overwrite` and
        `append` to be refused with `VAULT_CONTENT_CONFLICT` instead of overwriting a note that
        changed in between. `create` has no previous content, so it rejects `expected_hash`.
        """
        if mode == "create" and expected_hash:
            raise ToolError(
                "expected_hash cannot be used with mode='create': a note that does not exist yet has no "
                "previous content to compare against. Drop expected_hash, or use mode='overwrite' or "
                "'append' for an existing note."
            )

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
            commit_write(config, host, "write", path, apply, check, expected_hash)
        except PathGuardError as e:
            raise ToolError(str(e)) from e
        return f"wrote {path}"
