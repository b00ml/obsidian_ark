"""Shared fixture: a temp vault plus a real `ark serve` subprocess on a random port.

Every test talks to the server through an MCP client over Streamable HTTP and asserts
tool results and vault files. Nothing imports ark_core internals.
"""

import asyncio
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from mcp import Client

NOTES = {
    "笔记/方舟计划.md": "# 方舟计划\n\n第一行：目标\n第二行：范围\n第三行：风险\n第四行：里程碑\n",
    "笔记/读书/三体.md": "# 三体\n\n黑暗森林法则。\n",
    "收件箱.md": "# 收件箱\n\n待整理。\n",
    "raw/原文.md": "# 原始素材\n\n不可修改。\n",
}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _git(vault: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
        cwd=vault,
        check=True,
        capture_output=True,
    )


def make_vault(root: Path) -> Path:
    """A git-backed vault with `raw/` and a few Chinese notes, all committed."""
    vault = root / "vault"
    for rel, text in NOTES.items():
        path = vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    _git(vault, "init", "-q")
    _git(vault, "add", "-A")
    _git(vault, "commit", "-q", "-m", "initial notes")
    return vault


class ArkServer:
    """A running `ark serve` plus a way to call its tools."""

    def __init__(self, vault: Path, port: int, token: str | None):
        self.vault = vault
        self.port = port
        self.token = token  # unused until auth lands (ticket 02)
        self.url = f"http://127.0.0.1:{port}/mcp"

    def call(self, tool: str, **arguments):
        """Call one tool in a fresh MCP session; returns the CallToolResult."""

        async def run():
            async with Client(self.url) as client:
                return await client.call_tool(tool, arguments)

        return asyncio.run(run())

    def text(self, tool: str, **arguments) -> str:
        """Call a tool and return its text; fails the test if the tool errored."""
        result = self.call(tool, **arguments)
        assert not result.is_error, result.content
        return result.content[0].text


def _wait_until_listening(proc: subprocess.Popen, port: int, log: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"ark serve exited early:\n{proc.stderr.read().decode()}")
        with socket.socket() as s:
            s.settimeout(0.2)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise RuntimeError("ark serve did not start listening in time")


@pytest.fixture
def ark_server(tmp_path):
    """Start `ark serve` against a fresh temp vault; stop it after the test."""
    vault = make_vault(tmp_path)
    port = _free_port()
    (vault / "ark.toml").write_text(
        f'vault = "{vault.as_posix()}"\nreadonly = ["raw/"]\n\n'
        f'[core]\nlisten = "127.0.0.1:{port}"\n',
        encoding="utf-8",
    )
    # stderr goes to a file: an unread pipe fills up and blocks the server.
    log = tmp_path / "ark-serve.log"
    logfile = log.open("wb")
    proc = subprocess.Popen(
        [sys.executable, "-m", "ark_core", "serve"],
        cwd=vault,
        stdout=logfile,
        stderr=subprocess.STDOUT,
    )
    try:
        _wait_until_listening(proc, port, log)
        yield ArkServer(vault, port, token=None)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        logfile.close()
