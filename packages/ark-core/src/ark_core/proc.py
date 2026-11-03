"""Child processes that never flash a console window on Windows.

`ark serve` is started by the Obsidian plugin with `pythonw.exe`, the GUI-subsystem interpreter,
so the server process has no console at all. A console-subsystem child (`git`, most CLIs) started
without `CREATE_NO_WINDOW` then gets a brand new console window of its own — visible, for as long
as the child runs. That is why clicking History flashed a terminal: `history` runs `git log`.

Every child process Core starts must therefore go through `run`, which always passes the flag.
It is 0 off Windows, where the constant does not exist and the question does not arise.
"""

import subprocess
import sys
from typing import Any

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
    """`subprocess.run` that never opens a console window for a console-less parent."""
    kwargs.setdefault("creationflags", NO_WINDOW)
    return subprocess.run(args, **kwargs)  # noqa: S603 - the command is a fixed argument list
