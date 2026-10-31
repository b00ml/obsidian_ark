"""Git history for vault writes. Every write tool goes through `commit_write`."""

import subprocess
from collections.abc import Callable
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from ark_core.config import Config
from ark_core.paths import resolve_for_write

# Used for every git call so commits work even when the vault has no git identity.
_GIT = ["git", "-c", "user.name=ark", "-c", "user.email=ark@localhost", "--literal-pathspecs"]


def _git(vault: Path, *args: str) -> str:
    out = subprocess.run([*_GIT, *args], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8")


REVERT_PENDING = (
    "an undo hit a conflict and the vault is still mid-revert: resolve the conflicted files and run "
    "`git revert --continue`, or run `git revert --abort`, then try again"
)


def revert_in_progress(vault: Path) -> bool:
    """True while a conflicted `git revert` waits for the user."""
    return (vault / _git(vault, "rev-parse", "--git-path", "REVERT_HEAD").strip()).exists()


def _commit(vault: Path, message: str, rel: str) -> None:
    """Commit only `rel`; other files' staged or unstaged changes are left alone."""
    _git(vault, "add", "--", rel)
    _git(vault, "commit", "-q", "-m", message, "--only", "--", rel)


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
    if revert_in_progress(config.vault):
        raise ToolError(REVERT_PENDING)
    if check:
        check(target)
    rel = target.relative_to(config.vault.resolve()).as_posix()
    if _git(config.vault, "status", "--porcelain", "--untracked-files=all", "--", rel).strip():
        _commit(config.vault, f"ark({host}): snapshot {rel}", rel)
    apply(target)
    _commit(config.vault, f"ark({host}): {tool} {rel}", rel)
