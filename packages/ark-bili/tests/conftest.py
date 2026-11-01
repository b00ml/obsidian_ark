"""Fixture: the ark-bili extension as a stdio subprocess, upstream pointed at a fake Bilibili.

Tests call tools through an MCP stdio client and assert tool results, the extension's
stderr log, and the requests the fake upstream received. Nothing imports ark_bili.
"""

import sys
from pathlib import Path

import pytest
from ark_testkit import FakeUpstream, StdioExtension

sys.path.insert(0, str(Path(__file__).parent))
import fake_bilibili  # noqa: E402

CREDENTIALS = {"BILI_SESSDATA": "sess-secret-123", "BILI_JCT": "jct-secret-456", "BILI_BUVID3": "buvid-secret-789"}


@pytest.fixture
def upstream():
    with FakeUpstream() as fake:
        fake_bilibili.install(fake)
        yield fake


@pytest.fixture
def start_bili(upstream, tmp_path):
    """Factory: `start_bili(env={...}, env_file_text=None)` returns a `StdioExtension`.

    `env` is the whole process environment (default: no credentials) on top of the
    OS minimum; the upstream override is always added. `env_file_text` writes that text
    to an env file and passes `--env-file <path>`.
    """

    def start(env: dict[str, str] | None = None, env_file_text: str | None = None) -> StdioExtension:
        command = [sys.executable, "-m", "ark_bili"]
        if env_file_text is not None:
            env_file = tmp_path / "vault.env"
            env_file.write_text(env_file_text, encoding="utf-8")
            command += ["--env-file", str(env_file)]
        full_env = {"ARK_BILI_UPSTREAM": upstream.url, **(env or {})}
        return StdioExtension(command, full_env, tmp_path / "ark-bili.log")

    return start


@pytest.fixture
def bili(start_bili):
    """The extension with valid credentials in its environment."""
    return start_bili(env=CREDENTIALS)
