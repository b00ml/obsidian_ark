"""Children never open a console window.

`ark serve` runs under `pythonw.exe` (the Obsidian plugin starts it that way so no terminal
appears), which means the server process has no console of its own. Windows gives every
console-subsystem child started from a console-less parent a brand new console window, visible
for as long as the child runs. `history` runs `git log`, so without the flag every click on the
History panel flashed a terminal.
"""

import subprocess
import sys
from pathlib import Path

import pytest

from ark_core import proc


def test_no_window_flag_is_zero_off_windows():
    if sys.platform == "win32":
        assert proc.NO_WINDOW == subprocess.CREATE_NO_WINDOW
    else:
        assert proc.NO_WINDOW == 0


def test_run_passes_creationflags(monkeypatch):
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(proc.subprocess, "run", fake_run)
    proc.run(["git", "log"], capture_output=True)

    assert calls[0][0] == ["git", "log"]
    assert calls[0][1]["creationflags"] == proc.NO_WINDOW


def test_run_keeps_an_explicit_creationflags(monkeypatch):
    """A caller with its own flags is not overridden."""
    calls = []

    def fake_run(args, **kwargs):
        calls.append(kwargs)
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(proc.subprocess, "run", fake_run)
    proc.run(["git", "log"], creationflags=0x00000200)

    assert calls[0]["creationflags"] == 0x00000200


def test_history_runs_git_through_proc(tmp_path: Path, monkeypatch):
    """The History panel's data path must not be able to spawn a console window."""
    from ark_core import history

    vault = tmp_path / "vault"
    vault.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=vault, check=True, capture_output=True)

    seen = []
    real_run = proc.subprocess.run

    def spy(args, **kwargs):
        seen.append(kwargs.get("creationflags"))
        return real_run(args, **kwargs)

    # Patch the innermost call so the flag history's `git` actually receives is what gets checked.
    monkeypatch.setattr(proc.subprocess, "run", spy)
    # An empty repo has no HEAD, so `_git(..., check=True)` raises; the call itself is the point.
    with pytest.raises(subprocess.CalledProcessError):
        history._git(vault, "rev-parse", "--verify", "-q", "HEAD")

    assert seen, "history did not run git at all"
    assert all(flags == proc.NO_WINDOW for flags in seen)


def test_rollback_and_init_run_git_through_proc():
    """Guard the whole package: no module calls subprocess.run directly."""
    source_dir = Path(proc.__file__).parent
    for path in source_dir.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        if path.name == "proc.py":
            continue
        assert "subprocess.run(" not in text, f"{path.name} starts a child without the no-window flag"
        assert "subprocess.Popen(" not in text, f"{path.name} starts a child without the no-window flag"


@pytest.mark.parametrize("module", ["ark_core.history", "ark_core.rollback", "ark_core.init"])
def test_modules_import_proc(module):
    imported = __import__(module, fromlist=["proc"])
    assert hasattr(imported, "proc")
