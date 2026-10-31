"""The `history` and `undo` tools."""

import re
import subprocess
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core.config import Config
from ark_core.history import _GIT, _commit, _git
from ark_core.paths import PathGuardError, resolve_in_vault

# A commit is Ark's when its subject starts with this (see `commit_write`).
ARK_PREFIX = "ark("
SHA_WIDTH = 8
_REV = re.compile(r"[0-9a-fA-F]{4,40}")


def _ark_commit(vault: Path, rev: str) -> tuple[str, str]:
    """Resolve `rev` to (full sha, subject); refuse anything that is not an Ark commit."""
    if not _REV.fullmatch(rev):
        raise ToolError(f"not a commit id: {rev}")
    out = subprocess.run(
        [*_GIT, "show", "-s", "--format=%H%n%s", f"{rev}^{{commit}}"],
        cwd=vault,
        capture_output=True,
    )
    if out.returncode != 0:
        raise ToolError(f"no such commit: {rev}")
    sha, subject = out.stdout.decode("utf-8").splitlines()[:2]
    if not subject.startswith(ARK_PREFIX):
        raise ToolError(f"not an Ark commit, refusing to undo: {sha[:SHA_WIDTH]} {subject}")
    return sha, subject


def _nul_list(text: str) -> list[str]:
    return [item for item in text.split("\0") if item]


def _undo_one(vault: Path, host: str, sha: str, subject: str) -> str:
    """Revert one commit as a new commit; returns the new commit's short sha."""
    touched = _nul_list(_git(vault, "show", "--no-renames", "--name-only", "--format=", "-z", sha))
    # Keep the user's uncommitted edits to these files in a snapshot commit, as `write` does,
    # so the revert merges against them instead of failing or overwriting them.
    status = _git(vault, "status", "--porcelain", "--no-renames", "--untracked-files=all", "-z")
    dirty = [entry[3:] for entry in _nul_list(status) if entry[3:] in touched]
    if dirty:
        _git(vault, "add", "--", *dirty)
        _git(vault, "commit", "-q", "-m", f"ark({host}): snapshot {', '.join(dirty)}", "--only", "--", *dirty)
    _git(vault, "revert", "--no-commit", sha)
    staged = _nul_list(_git(vault, "diff", "--cached", "--name-only", "-z"))
    _git(vault, "commit", "-q", "-m", f"ark({host}): undo {sha[:SHA_WIDTH]} ({subject})", "--only", "--", *staged)
    return _git(vault, "rev-parse", "HEAD").strip()[:SHA_WIDTH]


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

    @mcp.tool()
    def undo(commit: str, host: str = "unknown") -> str:
        """Undo one Ark commit with `git revert`; the undo is a new commit and can itself be undone."""
        sha, subject = _ark_commit(config.vault, commit)
        new = _undo_one(config.vault, host, sha, subject)
        return f"undid {sha[:SHA_WIDTH]} in {new}"
