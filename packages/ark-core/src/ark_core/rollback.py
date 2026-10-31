"""The `history` and `undo` tools."""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core.config import Config
from ark_core.history import _git
from ark_core.paths import PathGuardError, resolve_in_vault

# A commit is Ark's when its subject starts with this (see `commit_write`).
ARK_PREFIX = "ark("
SHA_WIDTH = 8


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool()
    def history(path: str | None = None, limit: int = 20, diff: bool = False) -> str:
        """List the commits Ark made, newest first.

        `path` limits them to a note or directory, `limit` caps how many are listed,
        `diff` adds each commit's change.
        """
        pathspec: list[str] = []
        if path is not None:
            try:
                target = resolve_in_vault(config.vault, path)
            except PathGuardError as e:
                raise ToolError(str(e)) from e
            rel = target.relative_to(config.vault.resolve()).as_posix()
            if rel != ".":
                pathspec = ["--", rel]
        log = _git(config.vault, "log", "--format=%H\t%cs\t%s", *pathspec)
        rows = []
        for line in log.splitlines():
            sha, date, subject = line.split("\t", 2)
            if not subject.startswith(ARK_PREFIX):
                continue
            row = f"{sha[:SHA_WIDTH]}\t{date}\t{subject}"
            if diff:
                row += "\n" + _git(config.vault, "-c", "core.quotepath=off", "show", "--format=", sha)
            rows.append(row)
            if len(rows) >= limit:
                break
        return "\n".join(rows)
