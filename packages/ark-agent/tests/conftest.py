"""Test fixtures for ark-agent tests."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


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


@pytest.fixture
def collect_scheduler_tick(tmp_path, monkeypatch):
    """Freeze the serve scheduler's clock unless a scenario explicitly advances it."""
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
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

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


class ServeHandle:
    def __init__(self, vault, port, token, log, restart=None, stop=None):
        self._restart = restart
        self._stop = stop
        self.vault = vault
        self.port = port
        self.token = token
        self.log = log
        self.base = f"http://127.0.0.1:{port}"
        self.headers = {"Authorization": f"Bearer {token}"}

    def restart(self):
        """Stop the running `ark serve` and start a new process on the same vault and port."""
        self._restart()

    def stop(self):
        """Stop the running `ark serve`, so its cleanup has its chance to run."""
        self._stop()


@pytest.fixture
def start_serve(tmp_path):
    """Factory: run a real `ark serve` (with /v1) on a fresh git vault.

    `toml` is appended after `[core]`; `env` is appended to `.env`; `files` maps vault-relative
    paths to text written before the server starts (for example `mcp.json`).
    """
    import socket
    import subprocess
    import sys
    import time

    running = []

    def start(toml: str = "", env: str = "", files: dict | None = None,
              seed_commit: bool = False) -> ServeHandle:
        vault = tmp_path / "vault"
        vault.mkdir()
        git = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com"]
        (vault / "note.md").write_text("# note\n", encoding="utf-8")
        subprocess.run([*git, "init", "-q"], cwd=vault, check=True, capture_output=True)
        subprocess.run([*git, "add", "-A"], cwd=vault, check=True, capture_output=True)
        subprocess.run([*git, "commit", "-q", "-m", "initial"], cwd=vault, check=True, capture_output=True)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        (vault / "ark.toml").write_text(
            f'vault = "{vault.as_posix()}"\n\n[core]\nlisten = "127.0.0.1:{port}"\n{toml}',
            encoding="utf-8",
        )
        subprocess.run([sys.executable, "-m", "ark_core", "init"], cwd=vault, check=True, capture_output=True)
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
            subprocess.run([*git, "add", "-A"], cwd=vault, check=True, capture_output=True)
            subprocess.run([*git, "commit", "-q", "-m", "seed"], cwd=vault, check=True, capture_output=True)
        token = next(
            line.partition("=")[2]
            for line in (vault / ".env").read_text(encoding="utf-8").splitlines()
            if line.startswith("ARK_TOKEN=")
        )
        log = tmp_path / "ark-serve.log"

        def spawn():
            logfile = log.open("ab")
            proc = subprocess.Popen(
                [sys.executable, "-m", "ark_core", "serve"], cwd=vault, stdout=logfile, stderr=subprocess.STDOUT
            )
            running.append((proc, logfile))
            deadline = time.time() + 90
            while time.time() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f"ark serve exited early:\n{log.read_text(errors='replace')}")
                with socket.socket() as s:
                    s.settimeout(0.2)
                    if s.connect_ex(("127.0.0.1", port)) == 0:
                        return
                time.sleep(0.1)
            raise RuntimeError("ark serve did not start listening in time")

        def restart():
            proc, logfile = running[-1]
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            logfile.close()
            spawn()

        def stop():
            proc, logfile = running[-1]
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
            logfile.close()

        spawn()
        return ServeHandle(vault, port, token, log, restart, stop)

    yield start

    for proc, logfile in running:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        logfile.close()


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
