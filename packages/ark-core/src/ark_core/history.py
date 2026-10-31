"""Git history for vault writes. Every write tool goes through `commit_write`."""

import subprocess
from collections.abc import Callable
from pathlib import Path

from ark_core.config import Config
from ark_core.paths import resolve_in_vault

# Used for every git call so commits work even when the vault has no git identity.
_GIT = ["git", "-c", "user.name=ark", "-c", "user.email=ark@localhost", "--literal-pathspecs"]


def _git(vault: Path, *args: str) -> str:
    out = subprocess.run([*_GIT, *args], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8")


def commit_write(
    config: Config,
    host: str,
    tool: str,
    path: str,
    apply: Callable[[Path], None],
    check: Callable[[Path], None] | None = None,
) -> None:
    """Run one write: guard the path, check preconditions, apply the change, commit it.

    `check` runs after the guard and before anything touches the vault; it raises to
    refuse the write. The commit message is `ark(<host>): <tool> <path>`.
    """
    target = resolve_in_vault(config.vault, path)
    if check:
        check(target)
    apply(target)
    rel = target.relative_to(config.vault.resolve()).as_posix()
    _git(config.vault, "add", "--", rel)
    _git(config.vault, "commit", "-q", "-m", f"ark({host}): {tool} {rel}", "--only", "--", rel)
