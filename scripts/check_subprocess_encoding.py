"""A subprocess call that decodes with the machine's locale, not with the encoding it writes.

On a Windows dev box the locale is GBK. A child process that prints Chinese - git with a Chinese
path, yt-dlp with a Chinese title, `ark` itself - then raises `UnicodeDecodeError` on output that
was perfectly valid. That failure is easy to miss because it depends on the machine: the same call
is fine on Linux CI and broken locally.

Run it directly, or through pytest (`test_subprocess_encoding.py`):

    python scripts/check_subprocess_encoding.py
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".venv", "node_modules", "__pycache__", ".git", "dist", ".pytest_cache"}

#: Attribute calls that are subprocess by name: `subprocess.run(...)`, `proc.check_output(...)`.
SUBPROCESS_ATTRS = {
    "run", "call", "check_call", "check_output", "Popen", "getoutput", "getstatusoutput",
}
#: A bare `call(` / `run(` is ambiguous - `ark_server.call("remember", text=...)` is a tool call,
#: not a process - so only a bare name imported from `subprocess` counts.
SUBPROCESS_BARE = {"run", "call", "check_call", "check_output", "Popen"}


def _imported_from_subprocess(tree: ast.AST) -> set[str]:
    """Names bound by `from subprocess import run as r`; `import subprocess` binds nothing.

    A module that does `import subprocess` and then calls `ark_server.call(text=...)` is making a
    tool call, not a process call - so only an explicit name import can make a bare call suspicious.
    """
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "subprocess":
            names.update(alias.asname or alias.name for alias in node.names)
    return names


def _is_subprocess_call(node: ast.Call, imported: set[str]) -> bool:
    func = node.func
    if isinstance(func, ast.Attribute):
        receiver = func.value
        # `subprocess.run(...)` and `proc.check_output(...)` are processes; `server.call(...)` is
        # a tool call that happens to share the name. The receiver decides.
        if isinstance(receiver, ast.Name) and receiver.id == "subprocess":
            return func.attr in SUBPROCESS_ATTRS
        return func.attr in {"run", "check_output", "Popen", "check_call"}
    name = getattr(func, "id", "")
    return name in imported and name in SUBPROCESS_BARE


def offenders(root: Path = ROOT) -> list[str]:
    """Every `text=True` subprocess call with no explicit `encoding`, as `path:line`."""
    found = []
    for path in root.rglob("*.py"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        imported = _imported_from_subprocess(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not _is_subprocess_call(node, imported):
                continue
            keywords = {k.arg for k in node.keywords if k.arg}
            if "text" in keywords and "encoding" not in keywords:
                found.append(f"{path.relative_to(root).as_posix()}:{node.lineno}")
    return sorted(found)


def main() -> int:
    found = offenders()
    if not found:
        print("no subprocess call decodes with the locale")
        return 0
    print(f"{len(found)} subprocess call(s) read text without naming an encoding:")
    for line in found:
        print(f"  {line}")
    print(
        "\nPass encoding=\"utf-8\" (and errors=\"replace\" when the child's output is not yours):"
        "\n  git and yt-dlp print Chinese paths and titles, and the locale here is GBK."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
