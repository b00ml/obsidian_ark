"""Prepare a fresh git worktree so Python and frontend checks run without missing deps.

Linked git worktrees do not share `.venv/` or `node_modules/`. Missing `packages/ark-ui/node_modules`
in particular causes `packages/ark-obsidian`'s `tsc --noEmit` to fail with misleading
`Cannot find module 'preact'` errors even when the code is clean.

Usage (from the worktree root, or pass `--root <path>`):

    python scripts/setup_worktree.py
    python scripts/setup_worktree.py --backend-only
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def _run(cmd: list[str], cwd: Path) -> None:
    print(f"== [{cwd.name}] {' '.join(cmd)}", flush=True)
    env = {**os.environ, "PYTHONUTF8": "1"}
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync uv and frontend node_modules in a worktree.")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Worktree root directory")
    parser.add_argument("--backend-only", action="store_true", help="Skip npm install for ark-ui/ark-obsidian")
    parser.add_argument("--extra-transcribe", action="store_true", help="Include optional ark-bili transcribe extra")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    if not (root / "pyproject.toml").is_file():
        print(f"setup_worktree: {root} does not look like an ark-v2 checkout", file=sys.stderr)
        return 2

    uv_cmd = [sys.executable, "-m", "uv", "sync", "--all-packages", "--group", "dev"]
    if args.extra_transcribe:
        uv_cmd.extend(["--extra", "transcribe"])
    _run(uv_cmd, root)

    if not args.backend_only:
        npm = shutil.which("npm")
        if not npm:
            print("setup_worktree: npm not found on PATH", file=sys.stderr)
            return 2
        for pkg in ("packages/ark-ui", "packages/ark-obsidian"):
            pkg_dir = root / pkg
            if pkg_dir.is_dir():
                _run([npm, "install", "--no-audit", "--no-fund"], pkg_dir)

    print("== worktree ready", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
