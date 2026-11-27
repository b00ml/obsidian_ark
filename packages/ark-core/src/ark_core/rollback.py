"""The `history` and `undo` tools."""

import inspect
import re
from pathlib import Path
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ark_core import proc
from ark_core import contract
from ark_core.config import Config
from ark_core.history import _GIT, REVERT_PENDING, SNAPSHOT_RE, WRITE_LOCK, _git, revert_in_progress, _operations
from ark_core.paths import PathGuardError, resolve_in_vault

# A commit is Ark's when its subject starts with this (see `commit_write`).
ARK_PREFIX = "ark("
SHA_WIDTH = 8


def _is_ark(subject: str) -> bool:
    """An Ark operation: not the snapshot that saves the user's own edits."""
    return subject.startswith(ARK_PREFIX) and not SNAPSHOT_RE.match(subject)


_REV = re.compile(r"[0-9a-fA-F]{4,40}")


def _ark_commit(vault: Path, rev: str) -> tuple[str, str]:
    """Resolve `rev` to (full sha, subject); refuse anything that is not an Ark commit."""
    if not _REV.fullmatch(rev):
        raise ToolError(f"not a commit id: {rev}")
    out = proc.run(
        [*_GIT, "show", "-s", "--format=%H%n%s", f"{rev}^{{commit}}"],
        cwd=vault,
        capture_output=True,
    )
    if out.returncode != 0:
        raise ToolError(f"no such commit: {rev}")
    sha, subject = out.stdout.decode("utf-8").splitlines()[:2]
    if not _is_ark(subject):
        raise ToolError(f"not an Ark commit, refusing to undo: {sha[:SHA_WIDTH]} {subject}")
    return sha, subject


def _ark_range(vault: Path, first: str, last: str) -> list[tuple[str, str]]:
    """The Ark commits from `first` to `last` inclusive, newest first."""
    first_sha, _ = _ark_commit(vault, first)
    last_sha, _ = _ark_commit(vault, last)
    if proc.run([*_GIT, "merge-base", "--is-ancestor", first_sha, last_sha], cwd=vault).returncode != 0:
        raise ToolError(f"`from` must be an ancestor of `to`: {first} {last}")
    has_parent = proc.run([*_GIT, "rev-parse", "--verify", "-q", f"{first_sha}^"], cwd=vault, capture_output=True)
    # A root commit has no `^`: walk everything up to `last`.
    span = f"{first_sha}^..{last_sha}" if has_parent.returncode == 0 else last_sha
    revs = _git(vault, "log", "--format=%H%x09%s", span).splitlines()
    pairs = [tuple(line.split("	", 1)) for line in revs]
    return [(sha, subject) for sha, subject in pairs if _is_ark(subject)]


class _Conflict(Exception):
    """A revert hit later edits; `files` are the conflicted paths."""

    def __init__(self, files: list[str]):
        super().__init__(files)
        self.files = files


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
    reverted = proc.run([*_GIT, "revert", "--no-commit", sha], cwd=vault, capture_output=True)
    if reverted.returncode != 0:
        unmerged = _nul_list(_git(vault, "diff", "--name-only", "--diff-filter=U", "-z"))
        if not unmerged:
            raise ToolError(f"git revert failed: {reverted.stderr.decode('utf-8', 'replace').strip()}")
        # Leave the revert in progress: the conflicted files hold both sides for the user to settle.
        raise _Conflict(unmerged)
    # Commit only what the reverted commit touched: files the user staged on their own stay staged.
    _git(vault, "commit", "-q", "-m", f"ark({host}): undo {sha[:SHA_WIDTH]} ({subject})", "--only", "--", *touched)
    return _git(vault, "rev-parse", "HEAD").strip()[:SHA_WIDTH]


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def history(path: str | None = None, limit: int = 20, diff: bool = False, source: str | None = None) -> str:
        """List the commits Ark made, newest first.

        `path` limits them to a note or directory, `limit` caps how many are listed,
        `diff` adds each commit's change, `source` filters by the host that made the commit
        (exact match on the ark(<source>): prefix).

        Row format: SHA[:8]\\tYYYY-MM-DD\\tsubject
        """
        if limit < 1:
            raise ToolError(f"limit must be at least 1, got {limit}")
        if proc.run([*_GIT, "rev-parse", "--verify", "-q", "HEAD"], cwd=config.vault, capture_output=True).returncode:
            return ""  # no commit yet, so nothing Ark could have made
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
        source_prefix = f"ark({source}):" if source is not None else None
        for line in log.splitlines():
            sha, date, subject = line.split("\t", 2)
            if not _is_ark(subject):
                continue
            # Filter by source if specified
            if source_prefix is not None and not subject.startswith(source_prefix):
                continue
            row = f"{sha[:SHA_WIDTH]}\t{date}\t{subject}"
            if diff:
                row += "\n" + _git(config.vault, "-c", "core.quotepath=off", "show", "--format=", sha)
            rows.append(row)
            if len(rows) >= limit:
                break
        return "\n".join(rows)

    def undo(
        commit: str | None = None,
        from_: Annotated[str | None, Field(alias="from")] = None,
        to: str | None = None,
        host: str = "unknown",
    ) -> str:
        """Undo Ark commits with `git revert`: one `commit`, or the range `from`..`to` (inclusive).

        Each undo is a new commit, so history is never rewritten and an undo can be undone.
        A range is reverted newest to oldest. Undoing a snapshot that carried notification
        receipts or pending reminders can make them pending again, so those reminders may
        be delivered once more.
        """
        if commit is not None and (from_ is not None or to is not None):
            raise ToolError("pass either `commit`, or `from` and `to`")
        if commit is not None:
            chosen = [_ark_commit(config.vault, commit)]
        elif from_ is not None and to is not None:
            chosen = _ark_range(config.vault, from_, to)
        else:
            raise ToolError("pass either `commit`, or `from` and `to`")
        with WRITE_LOCK:
            # Block undo if any operation has uncommitted writes
            active = [state.operation_id for state in _operations.values() if state.vault == config.vault.resolve()]
            if active:
                op_ids = ", ".join(active)
                raise ToolError(
                    f"Cannot undo while operations have uncommitted writes: {op_ids}"
                )
            return _undo_all(config, host, chosen)

    def _undo_all(config: Config, host: str, chosen: list[tuple[str, str]]) -> str:
        if revert_in_progress(config.vault):
            raise ToolError(REVERT_PENDING)
        done: list[str] = []
        for i, (sha, subject) in enumerate(chosen):
            try:
                new = _undo_one(config.vault, host, sha, subject)
            except _Conflict as c:
                waiting = [s[:SHA_WIDTH] for s, _ in chosen[i + 1 :]]
                raise ToolError(
                    f"undoing {sha[:SHA_WIDTH]} conflicts with later edits in: {', '.join(c.files)}. "
                    f"Nothing was overwritten; the vault is left mid-revert with both sides in those files. "
                    f"Resolve them and run `git revert --continue`, or `git revert --abort` to give up. "
                    f"Already undone: {', '.join(done) or 'none'}. Not undone yet: {', '.join(waiting) or 'none'}."
                ) from c
            done.append(f"{sha[:SHA_WIDTH]} in {new}")
        return "\n".join(f"undid {line}" for line in done)

    # The SDK calls a tool with the schema name as keyword, and `from` is not a Python
    # parameter name: publish `undo`'s signature, accept `from`, hand it over as `from_`.
    def undo_tool(**arguments: object) -> str:
        arguments["from_"] = arguments.pop("from", None)
        return undo(**arguments)  # type: ignore[arg-type]

    undo_tool.__signature__ = inspect.signature(undo)  # type: ignore[attr-defined]
    undo_tool.__name__ = "undo"
    undo_tool.__doc__ = undo.__doc__
    mcp.tool(meta=contract.contract(contract.VAULT_WRITE, contract.CORE))(undo_tool)
