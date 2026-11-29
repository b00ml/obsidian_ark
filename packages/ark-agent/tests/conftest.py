"""Test fixtures for ark-agent tests.

The default `start_serve` runs the exact production assembly in this process: `ServerRuntime` -
the class the `ark serve` CLI runs - starts a real uvicorn on a random port with the real `/mcp`
and `/v1` routes, middlewares, extension children, external MCP servers and instance lock. A
vault is never built from scratch per test either: each worker commits one template Git vault
(`note.md`) once, and a test gets a `shutil.copytree` copy plus an in-process `init_vault`.

Tests that need a genuine OS process boundary - the external MCP lifecycle (its children must
outlive/track a real service process), vault-directory `.py` stand-in modules the child
`python -m` finds via its working directory, or the CLI entry itself - use
`start_serve_subprocess`, which spawns the real `python -m ark_core serve`.
"""

import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from ark_core.config import load_config
from ark_core.init import init_vault
from ark_core.server import ServerRuntime


_COLLECT_CLOCK_PATCH = '''
import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from ark_agent import scheduling

marker = Path(os.environ["COLLECT_TEST_CLOCK"])

def clock():
    return datetime(2026, 11, 23, 9, tzinfo=timezone.utc) + timedelta(minutes=marker.stat().st_size)

async def sleep(delay):
    target = clock() + timedelta(seconds=delay)
    while clock() < target:
        await asyncio.sleep(0.02)

class FastScheduler(scheduling.Scheduler):
    def __init__(self):
        super().__init__(clock=clock, sleep=sleep)

scheduling.Scheduler = FastScheduler
'''


_RESTART_CLOCK_PATCH = '''
import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from ark_agent import scheduling

marker = Path(os.environ["RESTART_TEST_CLOCK"])

def clock():
    base = datetime.fromisoformat(os.environ["ARK_CLOCK_BASE"])
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    return base + timedelta(seconds=marker.stat().st_size)

async def sleep(delay):
    marker.with_suffix(".armed").write_text("armed", encoding="utf-8")
    target = clock() + timedelta(seconds=delay)
    while clock() < target:
        await asyncio.sleep(0.02)

class FastScheduler(scheduling.Scheduler):
    def __init__(self):
        super().__init__(clock=clock, sleep=sleep)

scheduling.Scheduler = FastScheduler
'''


@pytest.fixture
def restart_scheduler_clock(tmp_path, monkeypatch):
    """Drive a subprocess scheduler through its production clock/sleep constructor seam.

    Marker-file bytes are virtual seconds and survive process restarts; ARK_CLOCK_BASE is
    read lazily on every clock call so rebasing the vault's .env takes effect in the child.
    """
    marker = tmp_path / "restart-clock"
    marker.touch()
    (tmp_path / "sitecustomize.py").write_text(_RESTART_CLOCK_PATCH, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("RESTART_TEST_CLOCK", str(marker))

    def advance(seconds=1):
        if seconds < 0:
            raise ValueError("restart clock only advances forward")
        with marker.open("ab") as stream:
            stream.write(b"." * seconds)

    return advance, marker.with_suffix(".armed")


@pytest.fixture
def collect_scheduler_tick(tmp_path, monkeypatch):
    """Freeze a SUBPROCESS serve scheduler's clock unless a scenario explicitly advances it.

    Only child processes need this delivery: the `sitecustomize.py` written beside the
    clock file (its `PYTHONPATH`) loads at interpreter startup and builds the production
    `Scheduler` with an injected clock/sleep (the same seam the in-process tests reach
    through `start_serve(clock=...)`). One appended byte advances the frozen clock one
    minute. In-process servers take `virtual_clock.VirtualClock` directly - the class-patch
    this fixture used to also perform on the already-imported scheduler is gone.
    """
    clock_file = tmp_path / "clock"
    clock_file.touch()
    (tmp_path / "sitecustomize.py").write_text(_COLLECT_CLOCK_PATCH, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("COLLECT_TEST_CLOCK", str(clock_file))

    def advance():
        with clock_file.open("ab") as stream:
            stream.write(b".")

    return advance


@pytest.fixture(autouse=True)
def fake_model_credentials(monkeypatch):
    """Give LiteLLM a key so it does not refuse the call before reaching FakeModel.

    The agent passes `api_key=None` and lets LiteLLM resolve the key from the environment
    (that is how the real vault `.env` key reaches DeepSeek); no test vault sets one.
    LiteLLM's remote model-cost-map fetch is also pinned to the bundled copy: a slow or
    failing fetch (raw.githubusercontent.com) otherwise injects seconds of delay into the
    first model call of a test, which shifts every timing-sensitive scenario.
    """
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "true")


class FakeModel:
    """OpenAI-compatible fake model endpoint for testing.

    Beyond the global `script` / `content`, `route(model_name, script)` gives one model name its
    own scripted replies (a per-name cursor, independent of the global one) — this is how tier
    tests tell which model served: `chat` / `fast` / `deep` are different model names hitting the
    same endpoint. Routing matches the model string LiteLLM actually sends, which is the config
    name without its `provider/` prefix (`openai/fake-fast` arrives as `fake-fast`).
    A script entry may carry `"think"`: its text is wrapped in `<think>...</think>` ahead of the
    entry's `content`, so a test can script a reasoning-model reply.
    Failover scenarios script failures per entry:
      {"status": 503}                     - this attempt answers with that HTTP error
                                            (SSE error chunk when the caller streams);
      {"status": 401, "echo_auth": true}  - the error message embeds the request's
                                            Authorization header, so redaction tests can
                                            prove the key never reaches a response;
      {"empty": true, "usage": {...}}     - the stream ends politely with no content and
                                            no tool calls (the empty reply);
      {"content": "hi", "break_with": 503} - content streams first, then the stream breaks
                                            with that error code (mid-stream failure);
      {"content_chunks": ["a", "b"]}      - each element is one content delta, verbatim:
                                            exact chunk boundaries for scenarios a word
                                            splitter cannot produce (a `<think>` tag cut
                                            in half across two chunks).
    """

    def __init__(self):
        self.requests = []
        self.content = "fake response"
        self.status = 200
        self.hang = False
        self.tokens = 100
        self.release = threading.Event()
        self.script = []
        self._script_index = 0
        self.routes: dict[str, list] = {}
        self._route_index: dict[str, int] = {}

        model = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path == "/v1/chat/completions":
                    content_length = int(self.headers["Content-Length"])
                    body = json.loads(self.rfile.read(content_length).decode())
                    model.requests.append(body)

                    def send_entry_error(status, message=None):
                        """A scripted failure with the real HTTP status, the way a live provider
                        reports an error that happens before any byte of the stream."""
                        if message is None:
                            message = f"HTTP {status}"
                        self.send_response(status)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps({"error": {"message": message, "type": "server_error", "code": status}}).encode())

                    if model.hang:
                        model.release.wait()

                    if model.status != 200:
                        if body.get("stream"):
                            self.send_response(200)
                            self.send_header("Content-Type", "text/event-stream")
                            self.end_headers()
                            error_chunk = {
                                "error": {
                                    "message": f"HTTP {model.status}",
                                    "type": "server_error",
                                    "code": model.status,
                                }
                            }
                            self.wfile.write(f"data: {json.dumps(error_chunk)}\n\n".encode())
                            self.wfile.write(b"data: [DONE]\n\n")
                        else:
                            self.send_response(model.status)
                            self.send_header("Content-Type", "application/json")
                            self.end_headers()
                            error = {
                                "error": {
                                    "message": f"HTTP {model.status}",
                                    "type": "server_error",
                                    "code": model.status,
                                }
                            }
                            self.wfile.write(json.dumps(error).encode())
                        return

                    # Get response from the model's own route, or the global script, or content
                    found = model._route_for(body.get("model", ""))
                    if found is not None:
                        route_key, route = found
                        index = model._route_index.get(route_key, 0)
                        if index < len(route):
                            model._route_index[route_key] = index + 1
                            response = route[index]
                        else:
                            response = {"content": ""}
                    elif model.script and model._script_index < len(model.script):
                        response = model.script[model._script_index]
                        model._script_index += 1
                    else:
                        response = {"content": model.content}
                    if callable(response):
                        response = response(body)
                    if isinstance(response, dict) and response.get("think"):
                        response = dict(response)
                        response["content"] = (
                            f"<think>{response['think']}</think>" + response.get("content", "")
                        )
                    if isinstance(response, dict) and response.get("status"):
                        # A scripted failure with the real HTTP status (a live provider reports
                        # a pre-stream error this way; keeping the code preserves classification).
                        message = f"HTTP {response['status']}"
                        if response.get("echo_auth"):
                            message = f"{message} auth={self.headers.get('Authorization')}"
                        send_entry_error(response["status"], message)
                        return
                    if isinstance(response, dict) and response.get("break_with"):
                        # Content first, then the stream breaks: a mid-stream failure.
                        code = response["break_with"]
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.end_headers()
                        chunk_id = "chatcmpl-fake"
                        model_name = body.get("model", "fake")
                        words = (response.get("content") or "").split()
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
                        error_chunk = {"error": {"message": f"HTTP {code}", "type": "server_error", "code": code}}
                        self.wfile.write(f"data: {json.dumps(error_chunk)}\n\n".encode())
                        self.wfile.write(b"data: [DONE]\n\n")
                        return
                    if isinstance(response, dict) and response.get("empty"):
                        # An empty reply: the stream closes politely, having said nothing.
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.end_headers()
                        chunk = {
                            "id": "chatcmpl-fake",
                            "object": "chat.completion.chunk",
                            "created": 0,
                            "model": body.get("model", "fake"),
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        }
                        if "usage" in response:
                            chunk["usage"] = response["usage"]
                        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                        self.wfile.write(b"data: [DONE]\n\n")
                        return

                    if body.get("stream"):
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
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
                                        "delta": {
                                            "role": "assistant",
                                            "tool_calls": response["tool_calls"],
                                        },
                                        "finish_reason": None,
                                    }
                                ],
                            }
                            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())

                        # Stream content as scripted chunks, verbatim (no word splitting)
                        if "content_chunks" in response:
                            for piece in response["content_chunks"]:
                                chunk = {
                                    "id": chunk_id,
                                    "object": "chat.completion.chunk",
                                    "created": 0,
                                    "model": model_name,
                                    "choices": [
                                        {
                                            "index": 0,
                                            "delta": {"content": piece},
                                            "finish_reason": None,
                                        }
                                    ],
                                }
                                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())

                        # Stream content word by word if present
                        if "content" in response:
                            words = response["content"].split()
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
                        # Include usage if provided in response
                        if "usage" in response:
                            chunk["usage"] = response["usage"]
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
        threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        ).start()

    def reply_with(self, candidates: list[dict]) -> None:
        self.content = json.dumps(candidates, ensure_ascii=False)

    def route(self, model_name: str, script: list) -> None:
        """Script one model name's replies; the name matches without its `provider/` prefix."""
        self.routes[model_name] = script

    def _route_for(self, model_name: str) -> tuple[str, list] | None:
        """This request's scripted replies as `(matched_key, script)`, or None."""
        for candidate in (model_name, model_name.split("/")[-1]):
            if candidate in self.routes:
                return candidate, self.routes[candidate]
        return None

    def close(self) -> None:
        self.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def fake_model():
    """Fake OpenAI-compatible model endpoint for testing."""
    model = FakeModel()
    yield model
    model.close()


@pytest.fixture
def save_manifest(tmp_path):
    """Persist the asserted public observations beside each scenario's vault/log.

    Callers project responses to semantic fields: generated IDs/timestamps are omitted,
    while meaningful event order, counts and sorted file groups are retained.
    """
    def save(observations):
        path = tmp_path / "result.json"
        path.write_text(json.dumps(observations, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        return json.loads(path.read_text(encoding="utf-8"))

    return save


_template: Path | None = None
_template_lock = threading.Lock()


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


def _build_template(root: Path) -> Path:
    """One git-committed notes vault (`note.md`), built once and then only ever copied."""
    vault = root / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("# note\n", encoding="utf-8", newline="\n")
    _git(vault, "init", "-q")
    _git(vault, "add", "-A")
    _git(vault, "commit", "-q", "-m", "initial")
    return vault


@pytest.fixture(scope="session")
def template_vault(tmp_path_factory):
    """The worker's pre-built Git template vault: one `git init/add/commit`, then copies.

    Every test gets a `shutil.copytree` of this directory (~10ms) instead of three git
    subprocesses; the module cache also lets a direct `make_vault` call copy instead of
    rebuilding when no fixture ran yet in this worker.
    """
    global _template
    with _template_lock:
        if _template is None:
            _template = _build_template(tmp_path_factory.mktemp("template-vault"))
    return _template


def make_vault(root: Path) -> Path:
    """A git-backed vault with one committed `note.md`, copied from the worker's template."""
    global _template
    vault = root / "vault"
    with _template_lock:
        if _template is None:
            # No fixture ran yet in this worker (a direct call from a test): build the
            # template now, so later calls in the same worker copy it too.
            _template = _build_template(root.parent / "template-vault")
        shutil.copytree(_template, vault)
    return vault


def _has_standin(files: dict[str, str] | None) -> bool:
    """Whether `files` carries `.py` stand-in modules.

    A stand-in only resolves when the vault is the serving process's working directory, which
    a child `python -m` searches before site-packages. An in-process runtime cannot offer
    that, so such a call transparently gets a real subprocess instead.
    """
    return bool(files) and any(rel.endswith(".py") for rel in files)


def _read_token(vault: Path) -> str:
    for line in (vault / ".env").read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key == "ARK_TOKEN":
            return value
    raise AssertionError(".env has no ARK_TOKEN")


class _StdoutTee:
    """The serving process's stdout is its service log; in-process, redirect it into the file.

    `report_startup` prints the `plugins:` line to stdout and uvicorn's dictConfig binds its
    own stream handlers to whatever `sys.stdout` is at startup, so a child's `ark-serve.log`
    holds both. Installing this before the runtime starts and restoring it after the stop
    gives the in-process assembly the same log surface for the same production code.
    """

    def __init__(self, log: Path):
        self._stream = log.open("a", encoding="utf-8")
        self._previous = sys.stdout
        sys.stdout = self

    def write(self, text: str) -> int:
        self._stream.write(text)
        self._stream.flush()
        return len(text)

    def flush(self) -> None:
        self._stream.flush()

    def isatty(self) -> bool:
        # uvicorn's DefaultFormatter probes this to decide on colors; a redirected child
        # stdout is not a tty either, so the log file stays free of ANSI escapes.
        return False

    def restore(self) -> None:
        if self._previous is None:
            return
        if sys.stdout is self:
            sys.stdout = self._previous
        self._previous = None
        self._stream.close()


def _reanchor_scheduling_clock() -> None:
    """Re-anchor the `ARK_CLOCK_BASE` seam for one server lifetime.

    `ark_agent.scheduling.wall_clock` answers `ARK_CLOCK_BASE + (now - _BOOT)`, where `_BOOT`
    is the moment the scheduler module loaded. A child process loads the module fresh at every
    boot, so the clock starts at the base; this process imports it once for every in-process
    server it will ever run, so without re-anchoring each start, a later server's clock would
    begin minutes ahead of its base and every clock-based scenario would fire early. Only the
    legacy ARK_CLOCK_BASE users remain on this seam (e.g. the reviews scenarios and the child
    processes); a `start_serve(clock=...)` scenario runs the injected virtual clock instead
    and skips the re-anchor.
    """
    from ark_agent import scheduling

    scheduling._BOOT = datetime.now(timezone.utc)


class _InprocessServe:
    """One in-process `ark serve`: the production `ServerRuntime` plus the log plumbing.

    The runtime owns the real assembly and lifecycle (instance lock, environment
    snapshot/restore, `history` cleanup). The file handler on the root logger captures what a
    child's stderr would (`ark.*` warnings); the stdout redirect captures what a child's
    stdout would (`report_startup`, uvicorn's own lines). A `clock` controller (something
    callable that also exposes an async `sleep(delay)` - `virtual_clock.VirtualClock`) rides
    the production `Scheduler(clock=..., sleep=...)` seam through
    `ServerRuntime(clock=...)`; the same controller object survives restarts, so
    the scenario's virtual time is continuous across a stop/start unless it is re-based.
    """

    def __init__(self, vault: Path, port: int, log: Path, clock=None):
        self.runtime: ServerRuntime | None = None
        self._handler = logging.FileHandler(log, encoding="utf-8")
        self._handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
        logging.getLogger("").addHandler(self._handler)
        self._tee = _StdoutTee(log)
        try:
            # Re-read the config from disk, exactly as a restarting child process would.
            if clock is None:
                _reanchor_scheduling_clock()
                self.runtime = ServerRuntime(load_config(vault / "ark.toml"))
            else:
                self.runtime = ServerRuntime(load_config(vault / "ark.toml"), clock=clock)
            self.runtime.start()
            self.runtime.wait_ready(30)
        except BaseException:
            # A failed start may still hold the lock/environment (wait_ready timeout keeps the
            # thread serving), so stop the runtime before detaching the log plumbing.
            if self.runtime is not None:
                try:
                    self.runtime.stop()
                except Exception:
                    pass  # a stuck runtime is reported by the original failure, not here
            self.release()
            raise

    def stop(self) -> None:
        """Graceful shutdown: full exit-stack teardown, then lock, port and environment."""
        if self.runtime is None:
            return  # already stopped and released (a restart that failed mid-way)
        self.runtime.stop()

    def release(self) -> None:
        """Detach the log plumbing (idempotent; after stop, or a failed start)."""
        self.runtime = None
        if self._tee is not None:
            self._tee.restore()
            self._tee = None
        if self._handler is not None:
            logging.getLogger("").removeHandler(self._handler)
            self._handler.close()
            self._handler = None


def _spawn_serve_child(vault: Path, port: int, log: Path) -> tuple[subprocess.Popen, object]:
    logfile = log.open("ab")
    proc = subprocess.Popen(
        [sys.executable, "-m", "ark_core", "serve"], cwd=vault, stdout=logfile, stderr=subprocess.STDOUT
    )
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            logfile.close()
            raise RuntimeError(f"ark serve exited early:\n{log.read_text(errors='replace')}")
        with socket.socket() as s:
            s.settimeout(0.2)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return proc, logfile
        time.sleep(0.1)
    proc.kill()
    logfile.close()
    raise RuntimeError("ark serve did not start listening in time")


def _stop_serve_child(state: dict) -> None:
    proc = state["proc"]
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)
    state["logfile"].close()


class ServeHandle:
    def __init__(self, vault, port, token, log, restart=None, stop=None, clock=None):
        self._restart = restart
        self._stop = stop
        self.vault = vault
        self.port = port
        self.token = token
        self.log = log
        self.clock = clock  # the injected virtual clock controller, or None (real time)
        self.base = f"http://127.0.0.1:{port}"
        self.headers = {"Authorization": f"Bearer {token}"}

    def restart(self):
        """Stop the running `ark serve` and start it again on the same vault and port.

        In-process this drives the real stop/start recovery path - incomplete-operation
        recovery, session-store hydration, plugin stop/start - not a fresh interpreter.
        """
        self._restart()

    def stop(self):
        """Stop the running `ark serve`, so its cleanup has its chance to run."""
        self._stop()


def _serve_factory(tmp_path, running, *, subprocess_mode: bool):
    """The shared `start_serve` body; `subprocess_mode` forces the real child process."""

    def start(toml: str = "", env: str = "", files: dict | None = None,
              seed_commit: bool = False, clock=None) -> ServeHandle:
        vault = make_vault(tmp_path)
        port = _free_port()
        (vault / "ark.toml").write_text(
            f'vault = "{vault.as_posix()}"\n\n[core]\nlisten = "127.0.0.1:{port}"\n{toml}',
            encoding="utf-8",
        )
        init_vault(vault)  # the same function `ark init` runs
        if env:
            with (vault / ".env").open("a", encoding="utf-8", newline="\n") as f:
                f.write(env)
        for rel, text in (files or {}).items():
            path = vault / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        if seed_commit:
            # Commit the seeded files *before* the service starts. Doing it afterwards races the
            # service's own startup writes - the second `git commit` in one worktree loses on
            # `index.lock` (exit 128), which shows up as a flake under parallel load.
            _git(vault, "add", "-A")
            _git(vault, "commit", "-q", "-m", "seed")
        token = _read_token(vault)
        log = tmp_path / "ark-serve.log"

        if subprocess_mode or _has_standin(files):
            if clock is not None:
                raise ValueError("a virtual clock controller cannot cross the process boundary: "
                                 "a child serve runs its own boot clock (ARK_CLOCK_BASE or a "
                                 "sitecustomize-injected clock)")
            state: dict = {}
            state["proc"], state["logfile"] = _spawn_serve_child(vault, port, log)

            def restart_child():
                _stop_serve_child(state)
                state["proc"], state["logfile"] = _spawn_serve_child(vault, port, log)

            def stop_child():
                if state.get("proc") is None:
                    return
                _stop_serve_child(state)
                state["proc"] = None
                if handle in running:
                    running.remove(handle)

            handle = ServeHandle(vault, port, token, log, restart_child, stop_child)
            running.append(handle)
            return handle

        holder: dict = {"server": _InprocessServe(vault, port, log, clock=clock)}

        def restart_runtime():
            # The real stop/start recovery path: the full exit-stack teardown, then a fresh
            # assembly that re-reads ark.toml (a restarted child sees config edits too).
            # Tolerates an already-stopped server (a scenario may stop first to let the
            # virtual clock cross the downtime, then restart onto the advanced moment).
            old = holder.get("server")
            if old is not None:
                holder["server"] = None
                try:
                    old.stop()
                finally:
                    old.release()
            holder["server"] = _InprocessServe(vault, port, log, clock=clock)
            if handle not in running:
                running.append(handle)

        def stop_runtime():
            server = holder.get("server")
            if server is None:
                return
            holder["server"] = None
            try:
                server.stop()
            finally:
                server.release()
            if handle in running:
                running.remove(handle)

        handle = ServeHandle(vault, port, token, log, restart_runtime, stop_runtime, clock=clock)
        running.append(handle)
        return handle

    return start


@pytest.fixture
def start_serve(tmp_path, template_vault):
    """Factory: serve a fresh vault with the exact production assembly, in this process.

    `ServerRuntime` - the class the `ark serve` CLI runs - starts a real uvicorn on a random
    port with the real `/mcp` and `/v1` routes and middlewares, real extension children and
    external MCP servers, the real instance lock and plugin host. Each test gets a
    `shutil.copytree` of this worker's committed template vault plus an in-process
    `init_vault`, so no two tests share a vault or a cold start. `toml` is appended after
    `[core]`; `env` is appended to `.env`; `files` maps vault-relative paths to text written
    before the server starts (for example `mcp.json`); `seed_commit` commits them first. The
    runtime snapshots and restores `os.environ` around its lifetime, and stopping it drops
    the vault's `history._operations` records, so sequential tests never leak state.

    `clock` injects a virtual clock controller (a callable answering the virtual now that
    also exposes an async `sleep(delay)` - `virtual_clock.VirtualClock`) into the serving
    scheduler through the production `Scheduler(clock=..., sleep=...)` seam: the scenario
    advances the clock to cross minute boundaries deterministically. Without one the server
    runs the production wall clock, exactly as the CLI does. The same controller object
    survives `restart()`; pass it only for in-process serves (a child process runs its own
    boot clock).

    A `.py` entry in `files` is a stand-in module only a child `python -m` (working directory
    = vault) can find, so such a call transparently runs the real `ark serve` child instead.

    Servers are stopped after the test.
    """
    running: list[ServeHandle] = []

    yield _serve_factory(tmp_path, running, subprocess_mode=False)

    for handle in list(running):
        handle.stop()


@pytest.fixture
def start_serve_subprocess(tmp_path, template_vault):
    """Factory: like `start_serve`, but the server runs as a real `python -m ark_core serve` child.

    For tests that need a genuine OS process boundary: an external MCP server whose children
    must be tracked against a real service process, the CLI entry itself, or a stand-in
    `.py` module resolved from the vault working directory. Same parameters as `start_serve`.
    """
    running: list[ServeHandle] = []

    yield _serve_factory(tmp_path, running, subprocess_mode=True)

    for handle in list(running):
        handle.stop()


@pytest.fixture(autouse=True)
def isolated_process_env():
    """Keep each test's process environment to itself.

    An in-process server loads the vault's `.env` into `os.environ` (`setdefault`, no undo by
    itself) and tests pass extra variables via `env=`; without a per-test snapshot one
    test's `ARK_AGENT_PENDING_EXPIRY_SECONDS` would reach the next test's server. The runtime
    restores the environment at every stop too; this is the belt around that braces.
    """
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


def work_commits(vault) -> int:
    """Ark snapshots that did work, ignoring a schedule's own progress note.

    A plugin with a minute-level schedule commits `scheduler.md` when it ticks, so a raw
    `rev-list --count` can report two snapshots for one operation whenever a tick lands inside
    the window. That is a timing accident, not a second write, so it is excluded everywhere a
    test asserts "exactly one snapshot".
    """
    import subprocess as _subprocess

    out = _subprocess.check_output(
        ["git", "-c", "core.quotepath=off", "log", "--format=%H%x09%s", "--name-only"],
        cwd=vault, text=True, encoding="utf-8")
    total, files = 0, []
    for line in out.splitlines():
        sha, tab, _subject = line.partition("\t")
        if tab and len(sha) == 40:
            if files and not (len(files) == 1 and files[0].endswith("/scheduler.md")):
                total += 1
            files = []
        elif line:
            files.append(line)
    if files and not (len(files) == 1 and files[0].endswith("/scheduler.md")):
        total += 1
    return total
