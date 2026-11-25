"""Trace records: what a turn actually did, in enough detail to replay it."""

import json
from pathlib import Path

import pytest

from ark_agent.agent import Agent
from ark_agent.trace import TraceRecorder
from ark_core.config import load_config
from ark_core.server import create_server


def _doc(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_recorder_writes_the_trajectory(tmp_path: Path):
    """A turn's steps, tool results and outcome end up in one file."""
    recorder = TraceRecorder(tmp_path, "turn-1", "session-1", mode="full")
    recorder.begin(messages=[{"role": "user", "content": "读 note.md"}], model_name="openai/fake", max_steps=20)
    step = recorder.model_call(
        round=1,
        duration_ms=12,
        prompt_tokens=100,
        completion_tokens=7,
        reasoning="先读文件",
        tool_calls=[{"id": "call_1", "name": "mcp__ark-core__read", "arguments": {"path": "note.md"}}],
    )
    recorder.tool_result(
        step,
        call_id="call_1",
        tool="mcp__ark-core__read",
        arguments={"path": "note.md"},
        result="# Test\nHello world",
        success=True,
        duration_ms=3,
    )
    recorder.confirmation(tool="write", decision="approve")
    recorder.outcome({"commit": "abc123", "files": 1})
    path = recorder.end()

    doc = _doc(path)
    assert doc["trace_version"] == 1
    assert doc["turn_id"] == "turn-1"
    assert doc["session_id"] == "session-1"
    assert doc["model"]["name"] == "openai/fake"
    assert doc["prompt"]["messages"][0]["content"] == "读 note.md"
    assert doc["totals"] == {"input_tokens": 100, "output_tokens": 7, "model_calls": 1, "tool_calls": 1}
    assert doc["confirmations"][0]["decision"] == "approve"
    assert doc["outcome"]["commit"] == "abc123"
    assert doc["error"] is None
    assert doc["duration_ms"] is not None

    (call,) = doc["steps"][0]["tool_calls"]
    assert call["tool"] == "mcp__ark-core__read"
    assert call["arguments"] == {"path": "note.md"}
    assert call["success"] is True
    assert call["result"] == "# Test\nHello world"
    assert call["duration_ms"] == 3
    assert doc["steps"][0]["reasoning"] == "先读文件"


def test_summary_mode_keeps_a_preview_only(tmp_path: Path):
    """`summary` trades replay fidelity for size: results are cut at 400 characters."""
    recorder = TraceRecorder(tmp_path, "turn-2", "session-1", mode="summary")
    recorder.begin(messages=[], model_name="openai/fake", max_steps=20)
    step = recorder.model_call(round=1, duration_ms=1, prompt_tokens=1, completion_tokens=1)
    recorder.tool_result(step, call_id="c", tool="read", result="x" * 5000, success=True)
    doc = _doc(recorder.end())

    call = doc["steps"][-1]["tool_calls"][0]
    assert len(call["result"]) == 400
    assert call["truncated"] is True
    assert call["result_chars"] == 5000


def test_full_mode_caps_but_keeps_the_body(tmp_path: Path):
    """`full` keeps whole results up to the field cap, so a turn can be replayed."""
    recorder = TraceRecorder(tmp_path, "turn-3", "session-1", mode="full", max_field_chars=12000)
    recorder.begin(messages=[], model_name="openai/fake", max_steps=20)
    step = recorder.model_call(round=1, duration_ms=1, prompt_tokens=1, completion_tokens=1)
    recorder.tool_result(step, call_id="c", tool="read", result="y" * 8000, success=True)
    doc = _doc(recorder.end())

    call = doc["steps"][-1]["tool_calls"][0]
    assert len(call["result"]) == 8000
    assert call["truncated"] is False


def test_off_mode_writes_nothing(tmp_path: Path):
    recorder = TraceRecorder(tmp_path, "turn-4", "session-1", mode="off")
    recorder.begin(messages=[], model_name="openai/fake", max_steps=20)
    assert recorder.end() is None
    assert not (tmp_path / ".ark" / "traces").exists()


def test_credentials_are_redacted(tmp_path: Path, monkeypatch):
    """A tool result that echoes the API key does not put the key in the trace."""
    monkeypatch.setenv("ARK_SECRET_TOKEN", "sk-very-secret-value")
    recorder = TraceRecorder(tmp_path, "turn-5", "session-1", mode="full")
    recorder.begin(messages=[{"role": "user", "content": "key is sk-very-secret-value"}], model_name="m", max_steps=20)
    doc = _doc(recorder.end())

    assert "sk-very-secret-value" not in json.dumps(doc)
    assert "$ARK_SECRET_TOKEN" in doc["prompt"]["messages"][0]["content"]


def test_tool_result_without_a_known_step_is_kept(tmp_path: Path):
    """A result whose step is unknown is recorded rather than dropped."""
    recorder = TraceRecorder(tmp_path, "turn-6", "session-1", mode="full")
    recorder.begin(messages=[], model_name="m", max_steps=20)
    recorder.model_call(round=1, duration_ms=1, prompt_tokens=0, completion_tokens=0)
    recorder.tool_result(None, call_id="orphan", tool="read", result="body", success=True)
    doc = _doc(recorder.end())

    orphan = doc["steps"][-1]["tool_calls"][0]
    assert orphan["call_id"] == "orphan"
    assert orphan["result"] == "body"


@pytest.mark.anyio
async def test_the_default_summary_mode_still_records_a_preview_of_the_view(tmp_path: Path, fake_model):
    """`summary` stays the default and stays a preview: the turn is recorded, the bodies are cut.

    A vault with no `[core] trace` setting gets `summary`. That mode has to keep working (the
    panel, `ark trace list` and the promoted cases all read these fields); it just never copies a
    whole note body into `.ark/`.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "ark.toml").write_text(
        f"""
vault = "."

[model]
chat = "openai/fake"
chat_api_base = "{fake_model.api_base}"

[budget.agent]
session_tokens = 10000
daily_tokens = 100000
"""
    )
    (vault / "note.md").write_text("# Test\n" + "x" * 5000, encoding="utf-8")
    fake_model.script = [
        {
            "tool_calls": [
                {
                    "id": "call_read",
                    "type": "function",
                    "function": {"name": "mcp__ark-core__read", "arguments": '{"path": "note.md"}'},
                }
            ]
        },
        {"content": "Done."},
    ]

    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="summary-session", vault=vault, core_server=create_server(config, recover=False))
    async for _ in agent.run_turn([{"role": "user", "content": "read it"}]):
        pass

    (trace,) = sorted((vault / ".ark" / "traces").rglob("*.json"))
    doc = _doc(trace)
    assert doc["mode"] == "summary"
    call = doc["steps"][0]["tool_calls"][0]
    assert len(call["result"]) == 400
    assert call["truncated"] is True
    # The view is recorded too, and is itself a preview rather than a body copy.
    assert doc["steps"][0]["view"]
    assert all(len(str(m.get("content") or "")) <= 400 for m in doc["steps"][0]["view"])


@pytest.mark.anyio
async def test_a_real_turn_leaves_a_replayable_trace(tmp_path: Path, fake_model):
    """One turn with a tool call produces a trace naming the tool and its result."""
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "ark.toml").write_text(
        f"""
vault = "."

[core]
trace = "full"

[model]
chat = "openai/fake"
chat_api_base = "{fake_model.api_base}"

[budget.agent]
session_tokens = 10000
daily_tokens = 100000
"""
    )
    (vault / "note.md").write_text("# Test\nHello world")
    fake_model.script = [
        {
            "tool_calls": [
                {
                    "id": "call_read",
                    "type": "function",
                    "function": {"name": "mcp__ark-core__read", "arguments": '{"path": "note.md"}'},
                }
            ]
        },
        {"content": "The note contains a greeting."},
    ]

    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="trace-session", vault=vault, core_server=create_server(config, recover=False))
    async for _ in agent.run_turn([{"role": "user", "content": "What is in note.md?"}]):
        pass

    traces = sorted((vault / ".ark" / "traces").rglob("*.json"))
    assert len(traces) == 1
    doc = _doc(traces[0])

    assert doc["mode"] == "full"
    # The trace stores the conversation as the model received it, system prompt included.
    contents = [message["content"] for message in doc["prompt"]["messages"]]
    assert "What is in note.md?" in contents
    assert len(doc["steps"]) == 2
    assert doc["steps"][0]["tool_calls"][0]["tool"] == "mcp__ark-core__read"
    assert "Hello world" in doc["steps"][0]["tool_calls"][0]["result"]
    assert doc["steps"][1]["text"].strip() == "The note contains a greeting."
    assert doc["totals"]["model_calls"] == 2
    assert doc["totals"]["tool_calls"] == 1
    assert doc["totals"]["input_tokens"] > 0
    assert doc["error"] is None
