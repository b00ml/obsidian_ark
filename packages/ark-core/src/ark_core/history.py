"""Git history for vault writes. Every write tool goes through `commit_write`."""

import re
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from ark_core.config import Config
from ark_core.paths import resolve_for_write

# Simple global for current operation ID (protected by WRITE_LOCK which serializes all writes)
_current_operation_id: str | None = None
_operation_lock = threading.Lock()


def set_operation_id(op_id: str | None) -> None:
    """Set the current operation ID (for in-process connections only)."""
    global _current_operation_id
    with _operation_lock:
        _current_operation_id = op_id


def get_operation_id() -> str | None:
    """Get the current operation ID, if any."""
    with _operation_lock:
        return _current_operation_id

# Used for every git call so commits work even when the vault has no git identity.
_GIT = ["git", "-c", "user.name=ark", "-c", "user.email=ark@localhost", "--literal-pathspecs"]


def one_line(value: str, what: str) -> str:
    """`value` stripped; a ToolError if it spans lines (it would break a commit message or frontmatter)."""
    if "\n" in value or "\r" in value:
        raise ToolError(f"{what} must be a single line")
    return value.strip()


def _git(vault: Path, *args: str) -> str:
    out = subprocess.run([*_GIT, *args], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8")


# The SDK runs sync tools on worker threads; one write (or undo) at a time keeps the index,
# the working tree and the commit it makes from interleaving.
WRITE_LOCK = threading.RLock()

# Subject of the commit that saves the user's own uncommitted edits before an Ark write.
# It is the user's work, so `history` and `undo` do not count it as an Ark operation.
SNAPSHOT_RE = re.compile(r"ark\([^)]*\): snapshot ")

REVERT_PENDING = (
    "an undo hit a conflict and the vault is still mid-revert: resolve the conflicted files and run "
    "`git revert --continue`, or run `git revert --abort`, then try again"
)


def head_commit(vault: Path) -> str:
    """The id of the current commit."""
    return _git(vault, "rev-parse", "HEAD").strip()


def revert_in_progress(vault: Path) -> bool:
    """True while a conflicted `git revert` waits for the user."""
    return (vault / _git(vault, "rev-parse", "--git-path", "REVERT_HEAD").strip()).exists()


def _commit(vault: Path, message: str, rels: list[str]) -> None:
    """Commit only `rels`; other files' staged or unstaged changes are left alone."""
    _git(vault, "add", "--", *rels)
    _git(vault, "commit", "-q", "-m", message, "--only", "--", *rels)


def _dirty(vault: Path, rels: list[str]) -> list[str]:
    """The subset of `rels` (plus the origin of a staged rename) with uncommitted changes."""
    entries = _git(vault, "status", "--porcelain", "-z", "--untracked-files=all", "--", *rels).split("\0")
    dirty, i = [], 0
    while i < len(entries) and entries[i]:
        dirty.append(entries[i][3:])
        if entries[i][0] in "RC":  # the next entry is the rename origin
            i += 1
            dirty.append(entries[i])
        i += 1
    return dirty


def _restore(vault: Path, rels: list[str]) -> None:
    """Put `rels` back to their last commit: unstage, undo edits, drop files the write created."""
    subprocess.run([*_GIT, "reset", "-q", "--", *rels], cwd=vault, capture_output=True)
    for rel in rels:
        in_head = subprocess.run([*_GIT, "cat-file", "-e", f"HEAD:{rel}"], cwd=vault, capture_output=True)
        if in_head.returncode == 0:
            _git(vault, "checkout", "HEAD", "--", rel)
        else:
            (vault / rel).unlink(missing_ok=True)


def commit_paths(
    config: Config,
    host: str,
    tool: str,
    label: str,
    rels: list[str],
    apply: Callable[[], None],
) -> None:
    """Run one write touching `rels` (vault-relative, already guarded) and commit it.

    Uncommitted changes in `rels` are first saved as a snapshot commit; other files
    are not touched. The commit message is `ark(<host>): <tool> <label>`. Refused while a
    conflicted revert is pending. If the write or its commit fails, `rels` go back to the
    last commit, so a refused call leaves no half-done state.

    When an operation ID is active (in-process only), the write executes but commits
    are deferred until `finish_operation` is called.
    """
    with WRITE_LOCK:
        if revert_in_progress(config.vault):
            raise ToolError(REVERT_PENDING)

        op_id = get_operation_id()

        if op_id:
            # Operation-tracked write: execute but don't commit yet
            try:
                apply()
            except BaseException:
                # Restore on failure
                _restore(config.vault, rels)
                raise
        else:
            # Normal write: commit immediately as before
            dirty = _dirty(config.vault, rels)
            if dirty:
                try:
                    _commit(config.vault, f"ark({host}): snapshot {', '.join(dirty)}", dirty)
                except BaseException:
                    # Only unstage: the user's edits stay in the working tree.
                    subprocess.run([*_GIT, "reset", "-q", "--", *dirty], cwd=config.vault, capture_output=True)
                    raise
            try:
                apply()
                _commit(config.vault, f"ark({host}): {tool} {label}", rels)
            except BaseException:
                _restore(config.vault, rels)
                raise


def commit_write(
    config: Config,
    host: str,
    tool: str,
    path: str,
    apply: Callable[[Path], None],
    check: Callable[[Path], None] | None = None,
) -> None:
    """Run one write: guard the path (outside the vault, readonly dirs), check preconditions, apply the change, commit it.

    `check` runs after the guard and before anything touches the vault; it raises to
    refuse the write. The commit message is `ark(<host>): <tool> <path>`.
    """
    target = resolve_for_write(config.vault, path, config.readonly)
    if check:
        check(target)
    rel = target.relative_to(config.vault.resolve()).as_posix()
    commit_paths(config, host, tool, rel, [rel], lambda: apply(target))
