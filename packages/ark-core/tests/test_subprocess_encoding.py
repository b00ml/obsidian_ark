"""The repo has no subprocess call that decodes with the machine's locale.

A child process that prints a Chinese path or title - git, yt-dlp, `ark` itself - raises
UnicodeDecodeError when read back with the GBK locale of a Windows dev box. The same call passes
on Linux CI, so the failure is invisible until it reaches a machine like this one: it cost a real
yt-dlp download a false "download failed" in `asr.py`.

`scripts/check_subprocess_encoding.py` walks the AST for `text=True` without `encoding=`, and
knows the difference between `subprocess.run(...)` and a tool call like `server.call(text=...)`.
These tests prove the checker still catches the first and ignores the second.
"""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _checker():
    path = ROOT / "scripts" / "check_subprocess_encoding.py"
    spec = importlib.util.spec_from_file_location("ark_encoding_check", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["ark_encoding_check"] = module
    spec.loader.exec_module(module)
    return module


def _scan(tmp_path: Path, body: str) -> list[str]:
    (tmp_path / "probe.py").write_text(body, encoding="utf-8")
    return _checker().offenders(tmp_path)


def test_flags_every_subprocess_call_that_names_no_encoding(tmp_path):
    found = _scan(
        tmp_path,
        "import subprocess\n"
        "subprocess.run(['git', 'log'], text=True)\n"
        "subprocess.check_output(['git', 'log'], text=True)\n"
        "from subprocess import run\n"
        "run(['git'], text=True)\n",
    )

    assert len(found) == 3, found


def test_accepts_a_call_that_names_an_encoding(tmp_path):
    assert _scan(
        tmp_path,
        "import subprocess\n"
        "subprocess.run(['git'], text=True, encoding='utf-8')\n"
        "subprocess.run(['git'], text=True, encoding='utf-8', errors='replace')\n",
    ) == []


def test_ignores_a_tool_call_that_happens_to_take_text(tmp_path):
    """`server.call('remember', text='x')` is a tool call, not a process."""
    assert _scan(
        tmp_path,
        "import subprocess\n"
        "server.call('remember', text='x')\n"
        "result = ark_server.call('edit', text='y')\n",
    ) == []


def test_ignores_a_call_that_decodes_the_bytes_itself(tmp_path):
    """No `text=True` means the bytes stay bytes and the locale never runs."""
    assert _scan(tmp_path, "import subprocess\nsubprocess.run(['git'], capture_output=True)\n") == []


def test_this_repository_is_clean():
    """The rule is only worth having if the tree satisfies it today."""
    assert _checker().offenders(ROOT) == []
