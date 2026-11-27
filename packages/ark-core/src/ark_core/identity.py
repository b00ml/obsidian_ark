"""The code identity of the running process: the git short hash of its source tree.

Two retro incidents were diagnosed against the wrong code because a long-running
`ark serve` outlived its deployment and nothing said which code it actually ran.
The startup line therefore carries the short hash, and this module is where it
comes from. Any failure to determine it - source tree outside a git repository,
git missing, git erroring - falls back to `unknown`; identity is observability,
never a reason to break startup.
"""

import functools
from pathlib import Path

from ark_core import proc

UNKNOWN = "unknown"


def _short_hash(source: Path) -> str:
    """Git short hash of the repository `source` lives in, or `unknown`.

    Walks up from `source` to the first `.git` (a file in worktrees, a directory
    otherwise), so an installed package pointing into its checkout is identified
    by that checkout's HEAD.
    """
    try:
        for directory in (source, *source.parents):
            if not (directory / ".git").exists():
                continue
            result = proc.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=directory,
                capture_output=True,
                text=True, encoding="utf-8",
                timeout=10,
            )
            if result.returncode == 0:
                short = result.stdout.strip()
                return short[:7] if len(short) >= 7 and all(c in "0123456789abcdef" for c in short[:7]) else UNKNOWN
            break  # inside a repository that cannot answer: report unknown, do not keep walking
    except Exception:
        pass
    return UNKNOWN


@functools.lru_cache(maxsize=1)
def code_identity() -> str:
    """The short hash of the source tree this process runs from, cached once per process.

    The answer cannot change while the process runs, so one lookup per process is
    enough and keeps the startup line cheap.
    """
    return _short_hash(Path(__file__).resolve())
