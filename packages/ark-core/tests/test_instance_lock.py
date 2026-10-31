"""One Core per vault: a second `ark serve` is refused, a dead one is taken over."""

import json
import subprocess
import sys


def _core_lock(vault) -> dict:
    return json.loads((vault / ".ark" / "core.lock").read_text(encoding="utf-8"))


def test_second_serve_on_same_vault_is_refused_with_pid_and_port(ark_server):
    first = _core_lock(ark_server.vault)

    second = subprocess.run(
        [sys.executable, "-m", "ark_core", "serve"],
        cwd=ark_server.vault,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert second.returncode != 0
    assert f"pid {first['pid']}" in second.stderr
    assert f"port {ark_server.port}" in second.stderr
