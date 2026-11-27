"""Install the repository's git hooks into .git/hooks.

`git hooks` are not versioned, so the hooks live in `scripts/hooks/` and this script copies them
into place. Run it once per clone:

    python scripts/install-git-hooks.py

Existing hooks that this script did not write are left alone (it compares the first line for the
`Installed by this script` marker); pass --force to replace them anyway.
"""

from __future__ import annotations

import argparse
import shutil
import stat
import subprocess
import sys
from pathlib import Path

MARKER = "Installed by `python scripts/install-git-hooks.py`"


def git_dir(repo: Path) -> Path:
    out = subprocess.run(
        ["git", "rev-parse", "--git-dir"], cwd=repo, capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout.strip()
    path = Path(out)
    return path if path.is_absolute() else repo / path


def install(repo: Path, force: bool) -> int:
    source = repo / "scripts" / "hooks"
    target = git_dir(repo) / "hooks"
    if not source.is_dir():
        print(f"no hooks to install: {source} is missing", file=sys.stderr)
        return 2
    target.mkdir(parents=True, exist_ok=True)
    installed = 0
    for hook in sorted(source.iterdir()):
        if not hook.is_file():
            continue
        destination = target / hook.name
        if destination.exists() and MARKER not in destination.read_text(encoding="utf-8", errors="replace"):
            if not force:
                print(f"kept {destination.name}: it was not written by this script (--force to replace)")
                continue
        shutil.copyfile(hook, destination)
        destination.chmod(destination.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        print(f"installed {destination.name} -> {destination}")
        installed += 1
    if not installed:
        print("nothing to install")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install scripts/hooks/* into .git/hooks")
    parser.add_argument("--force", action="store_true", help="replace hooks this script did not write")
    args = parser.parse_args(argv)
    return install(Path.cwd(), args.force)


if __name__ == "__main__":
    sys.exit(main())
