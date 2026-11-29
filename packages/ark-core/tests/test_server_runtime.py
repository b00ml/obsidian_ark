"""`ServerRuntime`: the `ark serve` assembly and lifecycle, run in-process.

The CLI and the fixtures must share one runtime, so the runtime's own behavior is what these
tests pin: it serves the real HTTP/MCP surface on a background thread, holds the vault's
instance lock while serving, stops gracefully (port and lock released, the process
environment restored, unfinished operation records dropped), restarts, and reports a startup
failure instead of hanging. Everything is observed through public seams: a raw MCP
`initialize` over HTTP, the OS file lock, `os.environ` and `history`.
"""

import http.client
import json
import os

import pytest

from ark_core import history
from ark_core.config import load_config
from ark_core.init import init_vault
from ark_core.lock import InstanceLockedError, instance_lock
from ark_core.server import ServerRuntime

from support import _free_port, make_vault


def _runtime(root, port=None, env_line: str = ""):
    """A vault prepared exactly the way `ark init` + `ark.toml` do it, and its config."""
    vault = make_vault(root)
    port = port or _free_port()
    (vault / "ark.toml").write_text(
        f'vault = "{vault.as_posix()}"\nreadonly = ["raw/"]\n\n[core]\nlisten = "127.0.0.1:{port}"\n',
        encoding="utf-8",
    )
    init_vault(vault)
    if env_line:
        with (vault / ".env").open("a", encoding="utf-8") as f:
            f.write(env_line)
    return load_config(vault / "ark.toml"), port


def _initialize(port: int, token: str) -> int:
    """One raw MCP `initialize` over HTTP; the status tells whether the app serves."""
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
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest("POST", "/mcp", skip_host=True, skip_accept_encoding=True)
        conn.putheader("Authorization", f"Bearer {token}")
        conn.putheader("Host", f"127.0.0.1:{port}")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Accept", "application/json, text/event-stream")
        conn.putheader("Content-Length", str(len(body.encode())))
        conn.endheaders(body.encode())
        return conn.getresponse().status
    finally:
        conn.close()


def test_a_started_runtime_serves_http_then_stops_cleanly(tmp_path):
    config, port = _runtime(tmp_path)
    runtime = ServerRuntime(config)
    runtime.start()
    try:
        runtime.wait_ready(timeout=30)
        assert _initialize(port, config.token) == 200
    finally:
        runtime.stop()

    with instance_lock(config.vault, port):  # the OS lock is free again
        pass


def test_stop_before_waiting_for_readiness_releases_the_service(tmp_path):
    config, port = _runtime(tmp_path, env_line="ARK_RUNTIME_TEST_MARKER=hello\n")
    runtime = ServerRuntime(config)
    runtime.start()
    runtime.stop()

    assert "ARK_RUNTIME_TEST_MARKER" not in os.environ
    with instance_lock(config.vault, port):
        pass

    runtime.start()
    try:
        runtime.wait_ready(timeout=30)
        assert _initialize(port, config.token) == 200
    finally:
        runtime.stop()


def test_a_second_runtime_on_the_same_vault_is_refused_while_one_serves(tmp_path):
    config, port = _runtime(tmp_path)
    runtime = ServerRuntime(config)
    runtime.start()
    try:
        runtime.wait_ready(timeout=30)
        with pytest.raises(InstanceLockedError):
            with instance_lock(config.vault, port):
                pass
    finally:
        runtime.stop()


def test_stop_restores_the_process_environment(tmp_path):
    config, port = _runtime(tmp_path, env_line="ARK_RUNTIME_TEST_MARKER=hello\n")
    runtime = ServerRuntime(config)
    runtime.start()
    try:
        runtime.wait_ready(timeout=30)
        assert os.environ.get("ARK_RUNTIME_TEST_MARKER") == "hello"
    finally:
        runtime.stop()

    assert "ARK_RUNTIME_TEST_MARKER" not in os.environ


def test_stop_forgets_the_vaults_active_operations(tmp_path):
    config, port = _runtime(tmp_path)
    with history.operation_scope(config.vault, "op-leak", host="test"):
        pass  # an operation a paused confirmation would have left open
    assert history.pause_operation("op-leak") is True

    runtime = ServerRuntime(config)
    runtime.start()
    runtime.wait_ready(timeout=30)
    runtime.stop()

    assert history.pause_operation("op-leak") is False


def test_restart_serves_again_on_the_same_vault(tmp_path):
    config, port = _runtime(tmp_path)
    runtime = ServerRuntime(config)
    runtime.start()
    runtime.wait_ready(timeout=30)
    assert _initialize(port, config.token) == 200

    runtime.restart()
    try:
        runtime.wait_ready(timeout=30)
        assert _initialize(port, config.token) == 200
    finally:
        runtime.stop()


def test_wait_ready_reports_a_startup_failure(tmp_path):
    first_config, port = _runtime(tmp_path / "first")
    holder = ServerRuntime(first_config)
    holder.start()
    holder.wait_ready(timeout=30)

    second_config, _ = _runtime(tmp_path / "second", port=port)  # same port, other vault
    failing = ServerRuntime(second_config)
    failing.start()
    try:
        with pytest.raises(RuntimeError):
            failing.wait_ready(timeout=30)
    finally:
        failing.stop()
        holder.stop()

    with instance_lock(second_config.vault, port):  # the failed runtime released its lock
        pass
