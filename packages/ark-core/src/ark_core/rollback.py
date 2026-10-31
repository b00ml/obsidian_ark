"""The `history` and `undo` tools."""

from mcp.server.mcpserver import MCPServer

from ark_core.config import Config
from ark_core.history import _git

# A commit is Ark's when its subject starts with this (see `commit_write`).
ARK_PREFIX = "ark("
SHA_WIDTH = 8


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool()
    def history() -> str:
        """List the commits Ark made, newest first."""
        log = _git(config.vault, "log", "--format=%H\t%cs\t%s")
        rows = []
        for line in log.splitlines():
            sha, date, subject = line.split("\t", 2)
            if subject.startswith(ARK_PREFIX):
                rows.append(f"{sha[:SHA_WIDTH]}\t{date}\t{subject}")
        return "\n".join(rows)
