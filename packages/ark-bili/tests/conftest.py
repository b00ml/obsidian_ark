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
from fake_bilibili import CREDENTIALS  # noqa: E402


@pytest.fixture
def upstream():
    with FakeUpstream() as fake:
        fake_bilibili.install(fake)
        yield fake


class Gate:
    """A file the fake transcriber waits for, so a test controls when a job finishes."""

    def __init__(self, path: Path):
        self.path = path

    def open(self) -> None:
        self.path.write_text("open")


@pytest.fixture
def gate(tmp_path):
    return Gate(tmp_path / "transcriber.gate")


@pytest.fixture
def start_bili(upstream, tmp_path, gate):
    """Factory: `start_bili(env={...}, env_file_text=None, transcriber=False)` returns a `StdioExtension`.

    `env` is the whole process environment (default: no credentials) on top of the
    OS minimum; the upstream override is always added. `env_file_text` writes that text
    to an env file and passes `--env-file <path>`. `transcriber=True` makes the extension
    use `fake_transcriber` (held back until `gate.open()`) instead of yt-dlp and Whisper.
    """

    def start(
        env: dict[str, str] | None = None, env_file_text: str | None = None, transcriber: bool = False
    ) -> StdioExtension:
        command = [sys.executable, "-m", "ark_bili"]
        if env_file_text is not None:
            env_file = tmp_path / "vault.env"
            env_file.write_text(env_file_text, encoding="utf-8")
            command += ["--env-file", str(env_file)]
        full_env = {"ARK_BILI_UPSTREAM": upstream.url, **(env or {})}
        if transcriber:  # swap the real yt-dlp + Whisper pipeline for fake_transcriber
            full_env |= {
                "ARK_BILI_TRANSCRIBER": "fake_transcriber:transcribe",
                "ARK_FAKE_GATE": str(gate.path),
                "PYTHONPATH": str(Path(__file__).parent),
            }
        return StdioExtension(command, full_env, tmp_path / "ark-bili.log")

    return start


@pytest.fixture
def bili(start_bili):
    """The extension with valid credentials in its environment."""
    return start_bili(env=CREDENTIALS)
