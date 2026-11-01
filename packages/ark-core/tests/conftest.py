"""Shared fixture: a temp vault plus a real `ark serve` subprocess on a random port.

Every test talks to the server through an MCP client over Streamable HTTP and asserts
tool results and vault files. Nothing imports ark_core internals.
"""

import asyncio
import http.client
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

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
    """A running `ark serve` plus ways to talk to it.

    `call`/`text` use the MCP client with the valid Bearer token. `post` sends a raw
    `initialize` request so tests control Authorization, Host and Origin exactly.
    """

    def __init__(self, vault: Path, port: int, token: str, log: Path):
        self.vault = vault
        self.port = port
        self.token = token
        self.log = log
        self.url = f"http://127.0.0.1:{port}/mcp"

    def call(self, tool: str, **arguments):
        """Call one tool in a fresh MCP session; returns the CallToolResult."""

        async def run():
            http_client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {self.token}"})
            async with http_client, Client(streamable_http_client(self.url, http_client=http_client)) as client:
                return await client.call_tool(tool, arguments)

        return asyncio.run(run())

    def tools(self):
        """The tools the server publishes, as MCP `Tool` objects (name, input_schema)."""

        async def run():
            http_client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {self.token}"})
            async with http_client, Client(streamable_http_client(self.url, http_client=http_client)) as client:
                return (await client.list_tools()).tools

        return asyncio.run(run())

    def text(self, tool: str, **arguments) -> str:
        """Call a tool and return its text; fails the test if the tool errored."""
        result = self.call(tool, **arguments)
        assert not result.is_error, result.content
        return result.content[0].text

    def post(self, headers: dict[str, str | None] | None = None) -> int:
        """POST an MCP `initialize` and return the HTTP status.

        Defaults carry the valid token and a local Host. `headers` overrides them;
        a value of None drops that header (e.g. `{"Authorization": None}`).
        """
        merged: dict[str, str | None] = {
            "Authorization": f"Bearer {self.token}",
            "Host": f"127.0.0.1:{self.port}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        merged.update(headers or {})
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            }
        )
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest("POST", "/mcp", skip_host=True, skip_accept_encoding=True)
            for name, value in merged.items():
                if value is not None:
                    conn.putheader(name, value)
            conn.putheader("Content-Length", str(len(body.encode())))
            conn.endheaders(body.encode())
            return conn.getresponse().status
        finally:
            conn.close()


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


def _read_token(vault: Path) -> str:
    for line in (vault / ".env").read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key == "ARK_TOKEN":
            return value
    raise AssertionError(".env has no ARK_TOKEN")


@pytest.fixture
def start_ark(tmp_path):
    """Factory: `start_ark(core_toml="...")` runs `ark init` and `ark serve` on a fresh vault.

    `core_toml` is appended inside the `[core]` table of ark.toml. Servers are stopped after the test.
    """
    running: list[tuple[subprocess.Popen, object]] = []

    def start(core_toml: str = "") -> ArkServer:
        vault = make_vault(tmp_path)
        port = _free_port()
        (vault / "ark.toml").write_text(
            f'vault = "{vault.as_posix()}"\nreadonly = ["raw/"]\n\n'
            f'[core]\nlisten = "127.0.0.1:{port}"\n{core_toml}',
            encoding="utf-8",
        )
        subprocess.run([sys.executable, "-m", "ark_core", "init"], cwd=vault, check=True, capture_output=True)
        # stderr goes to a file: an unread pipe fills up and blocks the server.
        log = tmp_path / "ark-serve.log"
        logfile = log.open("wb")
        proc = subprocess.Popen(
            [sys.executable, "-m", "ark_core", "serve"],
            cwd=vault,
            stdout=logfile,
            stderr=subprocess.STDOUT,
        )
        running.append((proc, logfile))
        _wait_until_listening(proc, port, log)
        return ArkServer(vault, port, _read_token(vault), log)

    yield start

    for proc, logfile in running:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        logfile.close()


@pytest.fixture
def ark_server(start_ark):
    """`ark serve` against a fresh temp vault with default config."""
    return start_ark()
