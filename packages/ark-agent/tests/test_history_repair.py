"""Tool-history pairing self-repair: the model request is always protocol-legal.

The promise is about what the model receives and what the buffer keeps, not about internals:
every `assistant.tool_calls` message is strictly followed by a `role: tool` receipt for each
of its call ids, orphan receipts are gone, and a history that was already paired comes back
untouched. The receipts the repair inserts are deterministic interruption notices.
"""

from pathlib import Path

import pytest

from ark_agent.history_repair import interruption_receipt, repair
from ark_core.config import load_config
from ark_core.server import create_server


def assistant_with_calls(*calls: tuple[str, str], text: str = "") -> dict:
    return {
        "role": "assistant",
        "content": text,
        "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": name, "arguments": "{}"}}
            for name, call_id in calls
        ],
    }


def tool(call_id: str, text: str = "结果") -> dict:
    return {"role": "tool", "tool_call_id": call_id, "content": text}


def user(text: str) -> dict:
    return {"role": "user", "content": text}


def call_ids(messages: list[dict]) -> list[str]:
    """Every call id an assistant message carries, in request order."""
    found = []
    for message in messages:
        for call in message.get("tool_calls") or []:
            found.append(call["id"])
    return found


def receipt_ids(messages: list[dict]) -> list[str]:
    return [message.get("tool_call_id") for message in messages if message.get("role") == "tool"]


def is_paired(messages: list[dict]) -> bool:
    """The protocol invariant: after each assistant with tool_calls, one receipt per call id,
    in order, before any other role speaks."""
    expected: list[str] = []
    for message in messages:
        if message.get("role") == "tool":
            if not expected or message.get("tool_call_id") != expected[0]:
                return False
            expected.pop(0)
            continue
        expected = [call["id"] for call in message.get("tool_calls") or []]
    return not expected


def test_a_missing_receipt_is_inserted_after_the_assistant_message():
    messages = [user("改一下"), assistant_with_calls(("mcp__ark-core__read", "call_1"))]

    repaired = repair(messages)

    assert is_paired(repaired)
    assert call_ids(repaired) == ["call_1"]
    assert receipt_ids(repaired) == ["call_1"]
    receipt = repaired[2]
    assert receipt["role"] == "tool"
    assert "中断" in receipt["content"]


def test_missing_receipts_follow_the_original_tool_calls_order():
    messages = [
        user("改一下"),
        assistant_with_calls(("mcp__ark-core__read", "call_a"), ("mcp__ark-core__outline", "call_b")),
        tool("call_b", "大纲"),
    ]

    repaired = repair(messages)

    # The repaired block reads in tool_calls order: a's interruption receipt first, then b's kept one.
    assert receipt_ids(repaired) == ["call_a", "call_b"]
    assert is_paired(repaired)
    assert repaired[3]["content"] == "大纲"  # the receipt that did arrive is kept verbatim


def test_an_orphan_tool_message_is_dropped():
    messages = [user("改一下"), tool("call_ghost", "没人调用过它")]

    repaired = repair(messages)

    assert repaired == [user("改一下")]
    assert receipt_ids(repaired) == []


def test_a_duplicate_tool_receipt_is_dropped():
    messages = [
        user("改一下"),
        assistant_with_calls(("mcp__ark-core__read", "call_1")),
        tool("call_1", "第一次"),
        tool("call_1", "重复"),
    ]

    repaired = repair(messages)

    assert receipt_ids(repaired) == ["call_1"]
    assert is_paired(repaired)


def test_a_paired_history_is_returned_unchanged():
    messages = [
        user("改一下"),
        assistant_with_calls(("mcp__ark-core__read", "call_1")),
        tool("call_1", "正文"),
        assistant_with_calls(text="改好了"),
        user("谢谢"),
    ]

    repaired = repair(messages)

    assert repaired is messages  # zero change, not a rebuilt copy


def test_a_cancelled_turn_keeps_its_call_and_gets_the_receipt_at_the_end():
    """The stream died after the assistant asked for tools: the call stays, the receipt arrives."""
    messages = [
        user("改一下"),
        assistant_with_calls(("mcp__ark-core__patch", "call_1")),
        assistant_with_calls(text="好的"),
    ]

    repaired = repair(messages)

    assert is_paired(repaired)
    # The inserted receipt closes the interrupted block before the next assistant speaks.
    assert repaired[2]["tool_call_id"] == "call_1"
    assert repaired[3]["role"] == "assistant"


def test_the_receipt_depends_on_the_declared_side_effect():
    def read_only(name):
        return "read"

    def vault_write(name):
        return "vault_write"

    assert "不得假设" in interruption_receipt("mcp__ark-core__patch", "vault_write")
    assert "重新调用" in interruption_receipt("mcp__ark-core__read", "read")
    assert "人工核实" in interruption_receipt("mcp__ext__send", "external_write")
    assert "结果未知" in interruption_receipt("mcp__ark-core__mystery", None)


def test_repair_uses_the_side_effect_callable_for_the_inserted_receipts():
    messages = [
        user("改一下"),
        assistant_with_calls(("mcp__ark-core__patch", "call_1"), ("mcp__ark-core__read", "call_2")),
    ]

    def side_effect_of(name):
        return "vault_write" if name.endswith("patch") else "read"

    repaired = repair(messages, side_effect_of=side_effect_of)

    assert repaired[2]["tool_call_id"] == "call_1"
    assert "不得假设它已生效" in repaired[2]["content"]
    assert repaired[3]["tool_call_id"] == "call_2"
    assert "重新调用" in repaired[3]["content"]


def test_repairs_across_several_turns_and_keeps_the_user_words():
    messages = [
        user("第一轮"),
        assistant_with_calls(("t", "call_1")),
        tool("call_1"),
        assistant_with_calls(text="第一轮答"),
        user("第二轮"),
        tool("call_ghost"),
        assistant_with_calls(("t", "call_2")),
    ]

    repaired = repair(messages)

    assert is_paired(repaired)
    assert [m["role"] for m in repaired] == ["user", "assistant", "tool", "assistant", "user", "assistant", "tool"]
    assert repaired[4]["content"] == "第二轮"


# ------------------------------------------------------------------ the agent seam


def make_agent(tmp_path: Path, fake_model, session_id: str = "repair"):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "ark.toml").write_text(
        f"""
vault = "."

[core]
listen = "127.0.0.1:8650"

[model]
chat = "openai/fake"
chat_api_base = "{fake_model.api_base}"

[budget.agent]
session_tokens = 100000
daily_tokens = 100000
""",
        encoding="utf-8",
    )
    (vault / "note.md").write_text("# 笔记\n第一行\n第二行\n", encoding="utf-8")

    from ark_agent.agent import Agent

    config = load_config(vault / "ark.toml")
    return Agent(config=config, session_id=session_id, vault=vault, core_server=create_server(config, recover=False))


@pytest.mark.anyio
async def test_a_turn_started_on_a_broken_buffer_sends_a_paired_request(tmp_path, fake_model):
    """A cancelled earlier turn left an unanswered call and an orphan receipt: the request the
    model now receives is strictly paired, and the buffer keeps the repair."""
    agent = make_agent(tmp_path, fake_model)
    agent.messages = [
        user("接着改"),
        assistant_with_calls(("mcp__ark-core__read", "call_lost")),
        tool("call_ghost", "孤儿"),
    ]
    fake_model.script = [{"content": "好的，我重新读取后再改。"}]

    events = [event async for event in agent.run_turn([user("接着改")])]

    assert "ark.error" not in [event["type"] for event in events]
    request = fake_model.requests[0]
    history = request["messages"]
    assert is_paired(history)
    assert receipt_ids(history) == ["call_lost"]  # the orphan is gone, the lost call is answered
    assert "中断" in history[3]["content"]
    # The buffer itself is repaired, not just the request: a checkpoint would read clean history.
    assert is_paired(agent.messages)
    assert receipt_ids(agent.messages) == ["call_lost"]


@pytest.mark.anyio
async def test_an_idempotent_second_pass_changes_nothing(tmp_path, fake_model):
    """Repairing an already-repaired buffer is a no-op: the same receipts are not duplicated."""
    agent = make_agent(tmp_path, fake_model)
    agent.messages = [user("接着改"), assistant_with_calls(("mcp__ark-core__read", "call_lost"))]
    fake_model.script = [{"content": "好的。"}]

    _ = [event async for event in agent.run_turn([user("接着改")])]

    repaired_once = list(agent.messages)
    assert repair(repaired_once) is repaired_once
