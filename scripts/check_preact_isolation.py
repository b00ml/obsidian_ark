"""A direct `preact` import outside `packages/ark-ui` ships a second Preact copy.

Preact's hook state lives on a module-level singleton (`__H`). When the Obsidian plugin and a
shared component each resolve their own `preact` copy, the component's hooks read the other
copy's slot table and every handler dies with `Cannot read properties of undefined (reading
'__H')` - at runtime, in the host, with the unit tests all green. This bit for real during
Spec 3a before the barrel re-export (`packages/ark-ui/src/index.ts` re-exports `h` and
`render`) became the one sanctioned path.

Host code imports shared primitives from the `ark-ui` barrel; only `packages/ark-ui` may name
`preact` (directly or via `preact/hooks`, `preact/jsx-runtime`, ...).

Run it directly or through the pre-commit hook of the same name:

    python scripts/check_preact_isolation.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCAN_DIRS = ["packages/ark-obsidian/src", "packages/ark-obsidian/tests", "plugins"]
SKIP_DIRS = {".venv", "node_modules", "__pycache__", ".git", "dist", "harness"}
EXTENSIONS = {".ts", ".tsx", ".js", ".mjs"}

#: `from 'preact'`, `from "preact/jsx-runtime"`, `require('preact')`, `import 'preact/compat'`.
IMPORT_RE = re.compile(
    r"""(?:from\s+|require\(\s*|import\s+)["']preact(?:/[\w/-]+)?["']"""
)


def violation(line: str) -> bool:
    return bool(IMPORT_RE.search(line))


def main() -> int:
    problems: list[str] = []
    for scan_dir in SCAN_DIRS:
        base = ROOT / scan_dir
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.suffix not in EXTENSIONS:
                continue
            if SKIP_DIRS & set(path.parts):
                continue
            for lineno, line in enumerate(
                path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
            ):
                if violation(line):
                    problems.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()}")

    if problems:
        print("direct preact imports outside packages/ark-ui (second-copy hazard):")
        for problem in problems:
            print(f"  {problem}")
        print("import shared primitives from the ark-ui barrel instead:")
        print("  packages/ark-obsidian -> ../../ark-ui/src/index")
        return 1
    print(f"preact isolation ok ({', '.join(SCAN_DIRS)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
