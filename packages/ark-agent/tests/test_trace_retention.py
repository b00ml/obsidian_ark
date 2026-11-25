"""`core.trace_keep_last`: a long `full` run must not fill the disk, and a promoted case must survive.

The rotation is observed from outside: the trace directory of the vault a real `ark serve` writes,
and the case directory an operator promoted a turn into.
"""

import json
import subprocess
from pathlib import Path

import pytest

from ark_agent.agent import Agent
from ark_agent.trace import TraceRecorder
from ark_core.config import load_config
from ark_core.server import create_server


def write_trace(vault: Path, turn: str, day: str, index: int) -> Path:
    """One finished trace, with a distinct mtime so `keep_last` has an order to work with."""
    recorder = TraceRecorder(vault, turn, "session", mode="full")
    recorder.started_at = f"{day}T10:00:{index:02d}+00:00"
    recorder.begin(messages=[{"role": "user", "content": f"第 {index} 轮"}], model_name="openai/fake", max_steps=20)
    path = recorder.end()
    import os
    import time

    stamp = time.time() - (1000 - index)
    os.utime(path, (stamp, stamp))
    return path


def traces(vault: Path) -> list[str]:
    return sorted(path.stem for path in (vault / ".ark" / "traces").rglob("*.json"))


def make_vault(tmp_path: Path, api_base: str, *, keep_last: int | None, agent_table: str = "") -> tuple[Path, object]:
    """A git vault with `trace = "full"` and the retention setting under test."""
    vault = tmp_path / "vault"
    vault.mkdir()
    core = 'trace = "full"\n' + (f"trace_keep_last = {keep_last}\n" if keep_last is not None else "")
    (vault / "ark.toml").write_text(
        f'''vault = "."

[core]
listen = "127.0.0.1:8650"
{core}

[model]
chat = "openai/fake"
chat_api_base = "{api_base}"

[budget.agent]
session_tokens = 100000
daily_tokens = 1000000

[agent]
{agent_table}
''',
        encoding="utf-8",
    )
    (vault / "note.md").write_text("# note\n内容。\n", encoding="utf-8")
    git = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com"]
    subprocess.run([*git, "init", "-q"], cwd=vault, check=True, capture_output=True)
    subprocess.run([*git, "add", "-A"], cwd=vault, check=True, capture_output=True)
    subprocess.run([*git, "commit", "-q", "-m", "initial"], cwd=vault, check=True, capture_output=True)
    return vault, load_config(vault / "ark.toml")


@pytest.mark.anyio
async def test_a_full_run_keeps_only_the_newest_traces(tmp_path: Path, fake_model):
    """Six turns with `core.trace_keep_last = 3` leave three traces: the newest three.

    This is the whole point of the setting — a long local `full` debugging session must not grow
    `.ark/traces` without bound, and the cleanup must happen without an operator remembering to run
    `ark trace prune`.
    """
    vault, config = make_vault(tmp_path, fake_model.api_base, keep_last=3)
    agent = Agent(config=config, session_id="retain", vault=vault, core_server=create_server(config, recover=False))

    for index in range(6):
        fake_model.script = [{"content": f"第 {index} 答。"}]
        async for _ in agent.run_turn([{"role": "user", "content": f"第 {index} 问"}]):
            pass

    kept = traces(vault)
    assert len(kept) == 3
    # Whatever survived is a whole, finished trace, ordered by when it started.
    surviving = sorted(
        (vault / ".ark" / "traces").rglob("*.json"), key=lambda path: path.stat().st_mtime
    )
    started = [json.loads(path.read_text(encoding="utf-8"))["started_at"] for path in surviving]
    assert started == sorted(started)
    assert all(json.loads(path.read_text(encoding="utf-8"))["ended_at"] for path in surviving)


@pytest.mark.anyio
async def test_retention_leaves_the_traces_alone_when_it_is_not_exceeded(tmp_path: Path, fake_model):
    """Two turns under a limit of three keep both: the rotation never prunes eagerly."""
    vault, config = make_vault(tmp_path, fake_model.api_base, keep_last=3)
    agent = Agent(config=config, session_id="retain", vault=vault, core_server=create_server(config, recover=False))

    for index in range(2):
        fake_model.script = [{"content": f"第 {index} 答。"}]
        async for _ in agent.run_turn([{"role": "user", "content": f"第 {index} 问"}]):
            pass

    assert len(traces(vault)) == 2


@pytest.mark.anyio
async def test_the_default_retention_is_five_hundred(tmp_path: Path, fake_model):
    """No `core.trace_keep_last` means 500, so an ordinary vault never prunes in a session."""
    vault, config = make_vault(tmp_path, fake_model.api_base, keep_last=None)

    assert config.core_trace_keep_last == 500
    agent = Agent(config=config, session_id="retain", vault=vault, core_server=create_server(config, recover=False))
    for index in range(3):
        fake_model.script = [{"content": f"第 {index} 答。"}]
        async for _ in agent.run_turn([{"role": "user", "content": f"第 {index} 问"}]):
            pass

    assert len(traces(vault)) == 3


@pytest.mark.anyio
async def test_rotation_spans_day_directories(tmp_path: Path, fake_model):
    """Old traces from previous days go first: the limit is on the whole directory, not one day."""
    vault, config = make_vault(tmp_path, fake_model.api_base, keep_last=2)
    (vault / ".ark" / "traces").mkdir(parents=True, exist_ok=True)
    write_trace(vault, "ancient", "2026-11-01", 0)
    write_trace(vault, "yesterday", "2026-11-24", 1)

    agent = Agent(config=config, session_id="retain", vault=vault, core_server=create_server(config, recover=False))
    for index in range(2):
        fake_model.script = [{"content": f"第 {index} 答。"}]
        async for _ in agent.run_turn([{"role": "user", "content": f"第 {index} 问"}]):
            pass

    kept = traces(vault)
    assert "ancient" not in kept and "yesterday" not in kept
    assert len(kept) == 2
    # An emptied day directory is removed, so the tree does not fill with husks.
    assert not (vault / ".ark" / "traces" / "2026-11-01").exists()


@pytest.mark.anyio
async def test_a_promoted_case_still_exists_after_its_trace_is_rotated_away(
    tmp_path: Path, fake_model
):
    """A case under `evals/cases/` is a copy, so rotation cannot take a regression case away.

    `ark trace prune` and the automatic rotation both only look inside `.ark/traces`. The case file
    carries its own turns and fixture, which is what makes it re-runnable once its source turn is
    gone — the promise the ticket makes about already-promoted cases.
    """
    vault, config = make_vault(tmp_path, fake_model.api_base, keep_last=1)
    cases = tmp_path / "evals" / "cases"
    cases.mkdir(parents=True)
    case = cases / "promoted.json"
    case.write_text(
        json.dumps(
            {
                "case_version": 1,
                "id": "promoted",
                "source": {"turn_id": "will-rotate-away"},
                "turns": ["第 0 问"],
                "fixture": {"note.md": "# note\n"},
                "config": {"readonly": ["raw/"], "auto_approve": []},
                "expected_behavior": ["调用 read"],
                "rubric": [{"id": "no-error", "layer": "outcome", "check": "no_error"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (vault / ".ark" / "traces").mkdir(parents=True, exist_ok=True)
    write_trace(vault, "will-rotate-away", "2026-11-01", 0)

    agent = Agent(config=config, session_id="retain", vault=vault, core_server=create_server(config, recover=False))
    for index in range(2):
        fake_model.script = [{"content": f"第 {index} 答。"}]
        async for _ in agent.run_turn([{"role": "user", "content": f"第 {index} 问"}]):
            pass

    assert "will-rotate-away" not in traces(vault)  # the source trace is gone
    record = json.loads(case.read_text(encoding="utf-8"))
    assert record["turns"] == ["第 0 问"] and record["fixture"] == {"note.md": "# note\n"}
