"""One Core per vault: a second `ark serve` is refused, a dead one is taken over."""

import json
import os
import signal
import socket
import subprocess
import sys
import time



def _core_lock(vault) -> dict:
    return json.loads((vault / ".ark" / "core.lock").read_text(encoding="utf-8"))


def _start_serve(vault, log) -> subprocess.Popen:
    """A fresh `ark serve` in its own process group, logging to a file."""
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    with log.open("ab") as logfile:
        return subprocess.Popen(
            [sys.executable, "-m", "ark_core", "serve"],
            cwd=vault,
            stdout=logfile,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )


def _wait_until_listening(proc, port) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        assert proc.poll() is None, "ark serve exited before listening"
        with socket.socket() as s:
            s.settimeout(0.2)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise AssertionError("ark serve did not start listening in time")


def _wait_port_closed(port) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with socket.socket() as s:
            s.settimeout(0.2)
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return
        time.sleep(0.1)
    raise AssertionError("killed Core is still listening")


def _interrupt(proc) -> None:
    """Ask `ark serve` to shut down the way Ctrl-C would."""
    proc.send_signal(signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGINT)


def _stop(proc, vault) -> None:
    """Shut down gracefully; fall back to a hard kill so a failing test never leaks a Core."""
    _interrupt(proc)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pid = _core_lock(vault).get("pid")
        if pid:
            os.kill(pid, signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)
        proc.kill()


def test_second_serve_on_same_vault_is_refused_with_pid_and_port(ark_server_subprocess):
    first = _core_lock(ark_server_subprocess.vault)

    second = subprocess.run(
        [sys.executable, "-m", "ark_core", "serve"],
        cwd=ark_server_subprocess.vault,
        capture_output=True,
        text=True, encoding="utf-8",
        timeout=30,
    )

    assert second.returncode != 0
    assert f"pid {first['pid']}" in second.stderr
    assert f"port {ark_server_subprocess.port}" in second.stderr


def test_killed_core_leaves_a_lock_that_the_next_serve_takes_over(ark_server_subprocess, tmp_path):
    pid = _core_lock(ark_server_subprocess.vault)["pid"]
    # ark_server_subprocess's fixture teardown tolerates an already-dead process.
    os.kill(pid, signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)  # hard kill
    ark_server_subprocess.proc.wait(timeout=10)  # Process termination precedes observing takeover.
    _wait_port_closed(ark_server_subprocess.port)

    proc = _start_serve(ark_server_subprocess.vault, tmp_path / "second.log")
    try:
        _wait_until_listening(proc, ark_server_subprocess.port)
        assert _core_lock(ark_server_subprocess.vault)["pid"] != pid
        assert "第一行：目标" in ark_server_subprocess.text("read", path="笔记/方舟计划.md")
    finally:
        _stop(proc, ark_server_subprocess.vault)


def test_lock_is_released_on_normal_exit(tmp_path):
    from support import make_vault, _free_port

    vault = make_vault(tmp_path)
    port = _free_port()
    (vault / "ark.toml").write_text(
        f'vault = "{vault.as_posix()}"\n\n[core]\nlisten = "127.0.0.1:{port}"\n',
        encoding="utf-8",
    )
    subprocess.run([sys.executable, "-m", "ark_core", "init"], cwd=vault, check=True, capture_output=True)
    first = _start_serve(vault, tmp_path / "first.log")
    try:
        _wait_until_listening(first, port)
    finally:
        _interrupt(first)  # Ctrl-C style shutdown, not a kill
        assert first.wait(timeout=10) is not None
    first_pid = _core_lock(vault)["pid"]

    second = _start_serve(vault, tmp_path / "second.log")
    try:
        _wait_until_listening(second, port)
        assert _core_lock(vault)["pid"] != first_pid
    finally:
        _stop(second, vault)
