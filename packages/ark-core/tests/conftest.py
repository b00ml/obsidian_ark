"""Shared fixture: a temp vault plus a real `ark serve` subprocess on a random port.

Every test talks to the server through an MCP client over Streamable HTTP and asserts
tool results and vault files. Nothing imports ark_core internals.
"""

import asyncio
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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

    def __init__(self, vault: Path, port: int, token: str, log: Path, proc: subprocess.Popen | None = None):
        self.vault = vault
        self.port = port
        self.token = token
        self.log = log
        # Absent when a test drives a server it did not start through this fixture; `stop()` then
        # has nothing to terminate, and the test owns the process's lifetime itself.
        self.proc = proc
        self.url = f"http://127.0.0.1:{port}/mcp"

    def call(self, tool: str, **arguments):
        """Call one tool in a fresh MCP session; returns the CallToolResult."""

        async def run():
            http_client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {self.token}"})
            async with http_client, Client(streamable_http_client(self.url, http_client=http_client)) as client:
                return await client.call_tool(tool, arguments)

        return asyncio.run(run())

    def stop(self) -> None:
        """Stop the server the way a user does, so cleanup has its chance to run."""
        if self.proc is None or self.proc.poll() is not None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)

    @staticmethod
    def pid_alive(pid: int) -> bool:
        """Whether `pid` is still a running process (Windows: `tasklist`, elsewhere: `os.kill(0)`)."""
        if sys.platform == "win32":
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
            ).stdout
            return str(pid) in out
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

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

    `core_toml` is appended after the `[core]` table of ark.toml, so it may add tables such as `[model]`.
    `env` is appended to the vault's `.env`, which `ark serve` reads into its environment. `files` maps
    vault-relative paths to text written before the server starts - a stand-in extension module, for
    instance, which `python -m` finds in the vault (the child's working directory) before site-packages.
    Servers are stopped after the test.
    """
    running: list[tuple[subprocess.Popen, object]] = []

    def start(core_toml: str = "", env: str = "", files: dict[str, str] | None = None) -> ArkServer:
        vault = make_vault(tmp_path)
        port = _free_port()
        (vault / "ark.toml").write_text(
            f'vault = "{vault.as_posix()}"\nreadonly = ["raw/"]\n\n'
            f'[core]\nlisten = "127.0.0.1:{port}"\n{core_toml}',
            encoding="utf-8",
        )
        subprocess.run([sys.executable, "-m", "ark_core", "init"], cwd=vault, check=True, capture_output=True)
        if env:
            with (vault / ".env").open("a", encoding="utf-8", newline="\n") as f:
                f.write(env)
        for rel, text in (files or {}).items():
            path = vault / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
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
        return ArkServer(vault, port, _read_token(vault), log, proc)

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


class FakeModel:
    """An OpenAI-compatible chat endpoint on a random port, run in the test process.

    Point `extract_api_base` at `api_base`. Set `content` (the model's reply), `status` (an HTTP
    error code instead of a reply), `hang` (never answer) or `tokens` (the usage it reports), and read
    `requests` (one dict per call: `headers`, `body`) to see what Core sent.

    For agent testing, use `script` (list of response dicts) to return scripted responses with tool_calls.
    Each script entry can have: content (str), tool_calls (list), or both.
    """

    def __init__(self):
        self.requests: list[dict] = []
        self.content = "[]"
        self.status = 200
        self.hang = False
        self.tokens = 100
        # Redaction tests only: when True, an error response embeds the request's
        # Authorization header, so a test can prove the key never reaches the output.
        self.echo_auth = False
        self.release = threading.Event()
        self.script: list[dict] = []
        self._script_index = 0
        model = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                model.requests.append({"headers": dict(self.headers), "body": body})
                if model.hang:
                    model.release.wait(120)
                    return
                if model.status != 200:
                    message = "fake failure"
                    if model.echo_auth:
                        message = f"{message} auth={self.headers.get('Authorization')}"
                    if body.get("stream"):
                        self.send_response(model.status)
                        self.send_header("Content-Type", "text/event-stream")
                        self.end_headers()
                        error_payload = {"error": {"message": message, "type": "fake_error"}}
                        self.wfile.write(f"data: {json.dumps(error_payload)}\n\n".encode())
                    else:
                        payload = {"error": {"message": message, "type": "fake_error"}}
                        data = json.dumps(payload).encode()
                        self.send_response(model.status)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                    return

                # Use script if available
                if model.script and model._script_index < len(model.script):
                    response = model.script[model._script_index]
                    model._script_index += 1
                else:
                    response = {"content": model.content}

                if body.get("stream"):
                    # Streaming response
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()

                    chunk_id = "chatcmpl-fake"
                    model_name = body.get("model", "fake")

                    # First chunk with tool_calls if present
                    if "tool_calls" in response:
                        chunk = {
                            "id": chunk_id,
                            "object": "chat.completion.chunk",
                            "created": 0,
                            "model": model_name,
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"role": "assistant", "tool_calls": response["tool_calls"]},
                                    "finish_reason": None,
                                }
                            ],
                        }
                        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())

                    # Content chunks
                    content = response.get("content", "")
                    if content:
                        # Split into small chunks for realistic streaming
                        words = content.split()
                        for i, word in enumerate(words):
                            chunk = {
                                "id": chunk_id,
                                "object": "chat.completion.chunk",
                                "created": 0,
                                "model": model_name,
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {"content": word + (" " if i < len(words) - 1 else "")},
                                        "finish_reason": None,
                                    }
                                ],
                            }
                            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())

                    # Final chunk
                    chunk = {
                        "id": chunk_id,
                        "object": "chat.completion.chunk",
                        "created": 0,
                        "model": model_name,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    }
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.write(b"data: [DONE]\n\n")
                else:
                    # Non-streaming response
                    message = {"role": "assistant"}
                    if "content" in response:
                        message["content"] = response["content"]
                    if "tool_calls" in response:
                        message["tool_calls"] = response["tool_calls"]

                    payload = {
                        "id": "chatcmpl-fake",
                        "object": "chat.completion",
                        "created": 0,
                        "model": body.get("model", "fake"),
                        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                        "usage": {
                            "prompt_tokens": model.tokens // 2,
                            "completion_tokens": model.tokens - model.tokens // 2,
                            "total_tokens": model.tokens,
                        },
                    }
                    data = json.dumps(payload).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.api_base = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def reply_with(self, candidates: list[dict]) -> None:
        self.content = json.dumps(candidates, ensure_ascii=False)

    def close(self) -> None:
        self.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def fake_model():
    model = FakeModel()
    yield model
    model.close()


@pytest.fixture(autouse=True)
def offline_model_costs(monkeypatch):
    """Keep LiteLLM from fetching its price catalogue over the network during a test.

    Without this, the first model call in each server process tries to download the cost map
    from raw.githubusercontent.com and waits through retries before falling back to the bundled
    copy. That is minutes of pure waiting across a suite, and it turns any network hiccup into a
    timing-sensitive failure. The agent-side fixtures pin the same variable for the same reason.
    """
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "true")


@pytest.fixture(autouse=True)
def isolated_process_env():
    """Keep each test's process environment to itself.

    The CLI tests drive `ark doctor` in-process, and a probe loads the vault's `.env`
    straight into `os.environ` (`setdefault`, no undo — right for a one-shot command,
    wrong for a shared pytest worker). Without a snapshot, the doctor suite's marker API
    key stayed in the worker and later tests asserting the exact Authorization header
    saw it. Snapshot and restore around every test, so no in-process CLI run can write
    into a neighbour's environment.
    """
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)
