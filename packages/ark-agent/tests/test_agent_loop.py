"""Test agent loop with tool calls."""

from pathlib import Path

import pytest

from ark_agent.agent import Agent
from ark_core import session_store
from ark_core.config import load_config
from ark_core.server import create_server


@pytest.mark.anyio
async def test_agent_executes_turn_with_tool_call(tmp_path: Path, fake_model):
    """Agent executes one turn: model calls tool, agent invokes it, model replies with text."""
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
    (vault / "note.md").write_text("# Test\nHello world")

    # Script: model asks to read note.md, then replies with text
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
    agent = Agent(config=config, session_id="test-session", vault=vault, core_server=create_server(config, recover=False))

    messages = [{"role": "user", "content": "What is in note.md?"}]
    events = []
    async for event in agent.run_turn(messages):
        events.append(event)

    # Debug: print all events if test fails
    event_types = [e["type"] for e in events]
    if "ark.error" in event_types:
        print("ERROR EVENTS:")
        for e in events:
            if e["type"] == "ark.error":
                print(f"  {e['data']}")
        print(f"ALL EVENTS: {[e['type'] for e in events]}")
        print(f"FAKE MODEL REQUESTS: {len(fake_model.requests)}")
        if fake_model.requests:
            print(f"LAST REQUEST: {fake_model.requests[-1]}")

    # Should have: ark.tool_call, ark.tool_result, chat.completion.chunk(s), ark.snapshot
    assert "ark.tool_call" in event_types
    assert "ark.tool_result" in event_types
    assert "chat.completion.chunk" in event_types
    assert "ark.snapshot" in event_types

    # Tool call event should have the read request
    tool_call_events = [e for e in events if e["type"] == "ark.tool_call"]
    assert len(tool_call_events) == 1
    assert tool_call_events[0]["data"]["tool"] == "mcp__ark-core__read"

    # Tool result event should have content
    tool_result_events = [e for e in events if e["type"] == "ark.tool_result"]
    assert len(tool_result_events) == 1
    assert "Hello world" in tool_result_events[0]["data"]["result"]

    # Completion chunks should reconstruct the final answer
    chunk_events = [e for e in events if e["type"] == "chat.completion.chunk"]
    deltas = [e["data"]["choices"][0]["delta"] for e in chunk_events]
    content_parts = [d.get("content", "") for d in deltas]
    reconstructed = "".join(content_parts)
    assert "greeting" in reconstructed.lower()

    # Snapshot events: one after tool call, one after final answer
    snapshot_events = [e for e in events if e["type"] == "ark.snapshot"]
    assert len(snapshot_events) == 2
    assert snapshot_events[0]["data"]["step"] == 1  # After tool call
    assert snapshot_events[1]["data"]["step"] == 2  # After final answer


@pytest.mark.anyio
async def test_second_model_call_keeps_the_assistant_tool_calls(tmp_path: Path, fake_model):
    """The follow-up request must repeat the assistant `tool_calls` it is answering.

    Draining the queue used to empty the same list stored on the assistant message, so the
    next call carried `tool_calls: []` and the provider rejected it
    ("Invalid 'messages[2].tool_calls': empty array. Expected an array with minimum length 1").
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
        {"content": "Done."},
    ]

    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="test-session", vault=vault, core_server=create_server(config, recover=False))
    async for _ in agent.run_turn([{"role": "user", "content": "What is in note.md?"}]):
        pass

    assert len(fake_model.requests) == 2
    follow_up = fake_model.requests[1]["messages"]
    assistant = next(m for m in follow_up if m["role"] == "assistant")
    assert assistant["tool_calls"], "the assistant tool_calls were emptied before the follow-up call"
    assert assistant["tool_calls"][0]["id"] == "call_read"
    # The tool result must still point at the call it answers.
    assert any(m.get("tool_call_id") == "call_read" for m in follow_up)


@pytest.mark.anyio
async def test_agent_stops_at_max_steps(tmp_path: Path, fake_model):
    """Agent stops after max_steps even if model keeps calling tools.

    Running out of steps is not an error any more: the turn spends its last model call on a
    tool-less summary of what it already found, and the record says why it ended that way.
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
session_tokens = 50000
daily_tokens = 100000
""",
        encoding="utf-8",
    )

    # Script: one search per step for every step the limit allows, then the wrap-up answer.
    fake_model.script = [
        *[
            {
                "tool_calls": [
                    {
                        "id": f"call_{i}",
                        "type": "function",
                        "function": {"name": "mcp__ark-core__search", "arguments": f'{{"query": "test{i}"}}'},
                    }
                ]
            }
            for i in range(5)  # exactly max_steps, so the next request is the wrap-up
        ],
        {"content": "已经查到的先答到这里。"},
    ]

    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="test-session", vault=vault, max_steps=5, core_server=create_server(config, recover=False))

    messages = [{"role": "user", "content": "Search everything"}]
    events = []
    async for event in agent.run_turn(messages):
        events.append(event)

    # Should have stopped at max_steps
    tool_call_events = [e for e in events if e["type"] == "ark.tool_call"]
    assert len(tool_call_events) <= 5

    # No error: the turn ends in an answer built from what it gathered.
    assert [e for e in events if e["type"] == "ark.error"] == []
    final_text = "".join(
        e["data"]["choices"][0]["delta"].get("content", "")
        for e in events
        if e["type"] == "chat.completion.chunk" and e["data"]["choices"][0]["delta"]
    )
    assert "已经查到的先答到这里" in final_text
    # The wrap-up request offered no tools, so the model could not start another round.
    assert not fake_model.requests[-1].get("tools")
    assert agent.max_steps == 5


@pytest.mark.anyio
async def test_a_model_failure_names_itself_with_code_and_message(tmp_path: Path, fake_model):
    """Every ark.error carries the unified shape: code + message (the old error key is gone)."""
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
""",
        encoding="utf-8",
    )
    # 503 on the only candidate: failover has nowhere to go, the step errors out.
    fake_model.script = [{"status": 503}]

    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="test-session", vault=vault, max_steps=5, core_server=create_server(config, recover=False))

    events = []
    async for event in agent.run_turn([{"role": "user", "content": "hi"}]):
        events.append(event)

    errors = [e for e in events if e["type"] == "ark.error"]
    assert errors, "the raising model must produce an ark.error"
    data = errors[0]["data"]
    assert data["code"] == "model"
    assert "503" in data["message"]  # the exhausted-chain narrative names every attempt
    assert "error" not in data


@pytest.mark.anyio
async def test_events_carry_the_numbers_the_panel_shows(tmp_path: Path, fake_model):
    """A tool's duration, a step's usage and the turn's totals travel with the events.

    The panel labels a trace "4 步 · 5.2s · 23.3k/426" while the turn is still running, so these
    numbers cannot wait for the closing snapshot.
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
        {"content": "Done."},
    ]

    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="test-session", vault=vault, core_server=create_server(config, recover=False))

    messages = [{"role": "user", "content": "Read note.md"}]
    events = [event async for event in agent.run_turn(messages)]

    result = next(e for e in events if e["type"] == "ark.tool_result")
    assert isinstance(result["data"]["duration_ms"], int)
    assert result["data"]["duration_ms"] >= 0

    snapshots = [e["data"] for e in events if e["type"] == "ark.snapshot"]
    # The step that ran the tool, then the step that answered.
    assert snapshots[0]["step"] == 1
    assert set(snapshots[0]["usage"]) == {"prompt", "completion"}
    assert isinstance(snapshots[0]["duration_ms"], int)
    # The closing snapshot carries the whole turn's spend.
    assert set(snapshots[-1]["totals"]) == {"input", "output"}
    assert snapshots[-1]["totals"]["input"] >= 0


@pytest.mark.anyio
async def test_a_pause_explains_what_the_tool_will_do(tmp_path: Path, fake_model):
    """The confirmation card leads with a sentence, not with the tool's raw arguments."""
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

    fake_model.script = [
        {
            "tool_calls": [
                {
                    "id": "call_demo",
                    "type": "function",
                    "function": {
                        "name": "mcp__demo__append_record",
                        "arguments": '{"text": "验收测试"}',
                    },
                }
            ]
        }
    ]

    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="test-session", vault=vault, core_server=create_server(config, recover=False))

    messages = [{"role": "user", "content": "记录一下"}]
    events = [event async for event in agent.run_turn(messages)]

    pending = next(e for e in events if e["type"] == "ark.pending_action")["data"]
    assert pending["tool"] == "mcp__demo__append_record"
    assert pending["summary"] == "会调用外部工具 demo/append_record（不在免确认名单）"
    # The raw arguments stay available for the folded section.
    assert pending["arguments"] == {"text": "验收测试"}


@pytest.mark.anyio
async def test_a_finished_turn_is_saved_as_a_session(tmp_path: Path, fake_model):
    """The conversation outlives the process: one file per session, written at the end of the turn."""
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
    (vault / "note.md").write_text("# Test\nHello world", encoding="utf-8")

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
        {"content": "笔记里有一句问候。"},
    ]

    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="sess-1", vault=vault, core_server=create_server(config, recover=False))
    async for _ in agent.run_turn([{"role": "user", "content": "note.md 里写了什么？"}]):
        pass

    record = session_store.load(vault, "sess-1")
    assert record is not None
    assert record["title"] == "note.md 里写了什么？"
    assert len(record["turns"]) == 1
    turn = record["turns"][0]
    assert turn["user"] == "note.md 里写了什么？"
    assert turn["assistant"] == "笔记里有一句问候。"
    # The tools record names where the call aimed: the short `target` the session file keeps
    # for the restart micro-summary, never a result body.
    assert turn["tools"] == [{"tool": "mcp__ark-core__read", "ok": True, "target": "note.md"}]
    assert turn["usage"]["input"] > 0

    # Hydrating replays the two speakers, so a resumed agent continues the same conversation.
    # A turn that ran tools rides with its deterministic operation side-note (≤ 60 tokens,
    # a path, never a body) ahead of the reply it belongs to.
    resumed = Agent(config=config, session_id="sess-1", vault=vault, core_server=create_server(config, recover=False))
    resumed.resume_from(record)
    assert resumed.messages == [
        {"role": "user", "content": "note.md 里写了什么？"},
        {"role": "assistant", "content": "[本轮操作摘要：读取 note.md]\n\n笔记里有一句问候。"},
    ]


@pytest.mark.anyio
async def test_a_resumed_session_sends_its_history_to_the_model(tmp_path: Path, fake_model):
    """Hydrating is only worth anything if the model actually sees the old turns.

    The plugin resends its own history each turn, so a broken build could still look
    fine there; a session resumed after a restart has nobody to resend for it.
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
    (vault / "note.md").write_text("# Test\nHello world", encoding="utf-8")

    fake_model.script = [{"content": "记得，你问过负责人是谁。"}]
    config = load_config(vault / "ark.toml")

    agent = Agent(config=config, session_id="sess-3", vault=vault, core_server=create_server(config, recover=False))
    agent.resume_from(
        {
            "turns": [
                {
                    "turn_id": "t-1",
                    "user": "方舟计划的负责人是谁？",
                    "assistant": "是小林。",
                    "tools": [],
                    "usage": {"input": 100, "output": 20},
                }
            ],
            "totals": {"turns": 1, "input": 100, "output": 20},
        }
    )

    async for _ in agent.run_turn([{"role": "user", "content": "我上一个问题问的是什么？"}]):
        pass

    sent = [message.get("content") for message in fake_model.requests[0]["messages"]]
    assert "方舟计划的负责人是谁？" in sent
    assert "是小林。" in sent
    assert "我上一个问题问的是什么？" in sent


@pytest.mark.anyio
async def test_a_session_that_lived_before_keeps_its_budget_spend(tmp_path: Path, fake_model):
    """A resumed session must not start its spend at zero, or it would get the whole budget again."""
    from ark_agent.usage import UsageTracker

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

    config = load_config(vault / "ark.toml")
    tracker = UsageTracker(vault)
    agent = Agent(config=config, session_id="sess-2", vault=vault, usage_tracker=tracker, core_server=create_server(config, recover=False))
    agent.resume_from(
        {
            "turns": [],
            "totals": {"turns": 2, "input": 600, "output": 40},
        }
    )

    assert tracker.get_session_tokens("sess-2") == 640

