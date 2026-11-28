"""Restart operation micro-summary over a real `ark serve` + FakeModel.

The promises live in three places the tests can actually observe: the session file gains a
short `target` per tool record (a path, never a body); a restarted session's first model
request carries a ≤ 60 estimated-token operation note for every turn that ran tools or
committed a snapshot; and a pure question turn comes back exactly as it was.
"""

import json

import httpx
from ark_core.context import estimate_tokens

from test_confirmation import ENV, events

TOML = """[model]
chat = "openai/fake-chat"
chat_api_base = "{api_base}"

[budget.agent]
session_tokens = 100000
daily_tokens = 100000
"""


def tool_call(name: str, call_id: str, **arguments) -> dict:
    return {
        "tool_calls": [
            {
                "index": 0,
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
            }
        ]
    }


def chat(server, session_id: str, text: str) -> list:
    body = {
        "model": "ark",
        "stream": True,
        "messages": [{"role": "user", "content": text}],
        "ark": {"session_id": session_id},
    }
    with httpx.Client(headers=server.headers, timeout=60) as client:
        with client.stream("POST", f"{server.base}/v1/chat/completions", json=body) as response:
            assert response.status_code == 200
            return list(events(response))


def session_record(server, session_id: str) -> dict:
    return json.loads((server.vault / ".ark" / "sessions" / f"{session_id}.json").read_text(encoding="utf-8"))


def request_messages(fake_model) -> list[dict]:
    return fake_model.requests[-1]["messages"]


def start(start_serve, fake_model, script: list):
    fake_model.route("fake-chat", script)
    return start_serve(toml=TOML.format(api_base=fake_model.api_base), env=ENV)


def test_a_working_turn_records_a_short_target_and_the_session_file_stays_light(start_serve, fake_model):
    server = start(
        start_serve,
        fake_model,
        script=[
            tool_call("mcp__ark-core__write", "call_w", path="笔记/新笔记.md", content="# 新笔记\n正文", mode="create"),
            {"content": "已创建并写好了。"},
        ],
    )
    seen = chat(server, "s1", "帮我新建一篇笔记")

    assert "ark.error" not in [event for event, _ in seen]
    turn = session_record(server, "s1")["turns"][0]
    assert turn["tools"] == [{"tool": "mcp__ark-core__write", "ok": True, "target": "笔记/新笔记.md"}]
    assert turn["commit"]
    # The target is a path, not a result body: the write receipt never lands in the record.
    assert "wrote" not in json.dumps(turn, ensure_ascii=False)


def test_a_restarted_session_sees_the_operation_note_in_its_first_request(start_serve, fake_model):
    server = start(
        start_serve,
        fake_model,
        script=[
            tool_call("mcp__ark-core__write", "call_w", path="笔记/新笔记.md", content="# 新笔记\n正文", mode="create"),
            {"content": "第一轮完成。"},
            {"content": "好的，就在那篇笔记上继续。"},
        ],
    )
    chat(server, "s1", "帮我新建一篇笔记")
    commit = session_record(server, "s1")["turns"][0]["commit"]

    server.restart()
    chat(server, "s1", "接着改刚才那篇笔记")

    hydrated = request_messages(fake_model)
    assistant = next(m for m in hydrated if m["role"] == "assistant")
    note, _, reply = assistant["content"].partition("\n\n")
    assert note.startswith("[本轮操作摘要：")
    assert "写入 笔记/新笔记.md" in note
    assert f"快照 {commit[:7]}" in note
    assert reply == "第一轮完成。"
    assert estimate_tokens(note) <= 60
    # No tool body travels back: the old receipt's own words are gone.
    assert "wrote 笔记/新笔记.md" not in json.dumps(hydrated, ensure_ascii=False)


def test_a_pure_question_turn_is_hydrated_without_any_note(start_serve, fake_model):
    server = start(
        start_serve,
        fake_model,
        script=[{"content": "第一次的回答。"}, {"content": "第二次的回答。"}],
    )
    chat(server, "s2", "一个纯问答的问题")

    server.restart()
    chat(server, "s2", "继续聊")

    assistant = next(m for m in request_messages(fake_model) if m["role"] == "assistant")
    assert assistant["content"] == "第一次的回答。"
    assert "本轮操作摘要" not in json.dumps(request_messages(fake_model), ensure_ascii=False)
