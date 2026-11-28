"""Watermark compaction over a real `ark serve` + FakeModel: the three-level gate holds.

A tiny `context_window` makes the watermark reachable with a handful of turns. The
compaction call is the non-streaming request the FakeModel records; what the tests assert
is what the model and the disk end up with: the follow-up request carries the validated
summary instead of the early turns (and the original turns when validation refuses), the
session file and the older traces on disk keep their evidence, and the trace names every
outcome (`compacted` / `skipped` / `rejected_validation` / `failed`).
"""

import json

import httpx

from test_confirmation import ENV, events

GOOD_SUMMARY = (
    "## 已讨论结论\n- 用户在逐轮核对方舟计划的章节\n\n"
    "## 关键笔记路径\n- 计划/第一章.md\n\n"
    "## 用户偏好与约定\n- 保留原句式，只核对事实\n\n"
    "## 未完成事项\n- 第二章尚未核对"
)

TOML = """[model]
chat = "openai/fake-chat"
chat_api_base = "{api_base}"
fast = "openai/fake-fast"
context_window = {window}

[budget.agent]
session_tokens = 100000
daily_tokens = 100000
"""


def long_line(label: str) -> str:
    """One turn's content, long enough to push the projection over the watermark."""
    return f"{label}：" + "这是方舟计划核对过程中需要逐段确认与记录的一段相当长的中文内容。" * 6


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


def non_stream_requests(fake_model) -> list[dict]:
    return [request for request in fake_model.requests if not request.get("stream")]


def trace_files(server) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in (server.vault / ".ark" / "traces").rglob("*.json")}


def compaction_records(server) -> list[dict]:
    traces = [json.loads(data.decode("utf-8")) for data in trace_files(server).values()]
    found = [trace["compaction"] for trace in traces if trace.get("compaction")]
    return sorted(found, key=lambda record: record["at"])


def start(start_serve, fake_model, *, window: int | None, summary_script: list | None):
    """A server whose compression is served by the fast tier; `summary_script` is its reply."""
    toml = TOML.format(api_base=fake_model.api_base, window=window if window else 0)
    if window is None:
        toml = toml.replace("context_window = 0\n", "")
    if summary_script is not None:
        fake_model.route("fake-fast", summary_script)
    return start_serve(toml=toml, env=ENV)


def run_three_turns(server, session_id: str):
    chat(server, session_id, long_line("第一轮的背景"))
    chat(server, session_id, long_line("第二轮的背景"))
    chat(server, session_id, long_line("第三轮的背景"))


def test_the_watermark_compacts_the_early_turns_and_the_disk_keeps_its_evidence(start_serve, fake_model):
    server = start(start_serve, fake_model, window=600, summary_script=[{"think": "内部独白，不许进摘要", "content": GOOD_SUMMARY}])
    fake_model.route(
        "fake-chat",
        [
            {"content": long_line("第一轮的结论")},
            {"content": long_line("第二轮的结论")},
            {"content": long_line("第三轮的结论")},
            {"content": "第四轮的结论。"},
        ],
    )
    run_three_turns(server, "s1")
    session_before = json.loads((server.vault / ".ark" / "sessions" / "s1.json").read_text(encoding="utf-8"))
    old_traces = trace_files(server)

    seen = chat(server, "s1", "第四轮：请继续核对")

    assert "ark.error" not in [event for event, _ in seen]

    # The compression call went to the fast tier, non-streaming, carrying the early transcript.
    compression = non_stream_requests(fake_model)
    assert len(compression) == 1
    assert compression[0]["model"] == "fake-fast"
    prompt = compression[0]["messages"][0]["content"]
    assert "会话历史压缩助手" in prompt
    assert "第一轮的背景" in prompt
    assert "已讨论结论" in prompt

    # The follow-up request carries the summary in place of the early turns; the recent and
    # current turns stay whole, and the reasoning monologue never reaches the request.
    contents = json.dumps(fake_model.requests[-1]["messages"], ensure_ascii=False)
    assert "历史压缩摘要" in contents
    assert "已讨论结论" in contents and "第二章尚未核对" in contents
    assert "内部独白" not in contents
    assert "第一轮的背景" not in contents  # the early turn is replaced
    assert long_line("第三轮的结论") in contents  # the recent completed turn stays
    assert "第四轮：请继续核对" in contents  # the current turn stays

    # The disk keeps its evidence: the session record still holds the original turns and no
    # summary text; the older trace files are byte for byte what they were.
    session_after = json.loads((server.vault / ".ark" / "sessions" / "s1.json").read_text(encoding="utf-8"))
    assert session_after["turns"][:3] == session_before["turns"]
    assert "历史压缩摘要" not in json.dumps(session_after, ensure_ascii=False)
    for name, data in old_traces.items():
        assert trace_files(server).get(name) == data

    # The trajectory names every outcome: the early turns were under the keep window and got
    # skipped; the fourth turn compressed, on the fast tier, replacing at least one whole turn.
    records = compaction_records(server)
    assert [record["status"] for record in records] == ["skipped", "skipped", "skipped", "compacted"]
    assert records[-1]["model"] == "openai/fake-fast"
    assert records[-1]["replaced_messages"] >= 2


def test_a_refusal_reply_is_rejected_and_the_original_history_is_kept(start_serve, fake_model):
    server = start(
        start_serve,
        fake_model,
        window=600,
        summary_script=[{"content": f"抱歉，不能帮你压缩这段对话。{GOOD_SUMMARY}"}],
    )
    fake_model.route("fake-chat", [{"content": long_line("第N轮的结论")} for _ in range(3)] + [{"content": "第四轮的结论。"}])
    run_three_turns(server, "s1")

    seen = chat(server, "s1", "第四轮：请继续核对")

    assert "ark.error" not in [event for event, _ in seen]
    assert len(non_stream_requests(fake_model)) == 1  # one compression attempt, not retried
    contents = json.dumps(fake_model.requests[-1]["messages"], ensure_ascii=False)
    assert "历史压缩摘要" not in contents
    assert "第一轮的背景" in contents  # the original turns are all still there
    records = compaction_records(server)
    assert records[-1]["status"] == "rejected_validation"
    assert "refusal" in records[-1]["reason"]


def test_an_empty_reply_is_rejected_the_same_way(start_serve, fake_model):
    server = start(start_serve, fake_model, window=600, summary_script=[{"content": ""}])
    fake_model.route("fake-chat", [{"content": long_line("第N轮的结论")} for _ in range(3)] + [{"content": "第四轮的结论。"}])
    run_three_turns(server, "s1")

    seen = chat(server, "s1", "第四轮：请继续核对")

    assert "ark.error" not in [event for event, _ in seen]
    contents = json.dumps(fake_model.requests[-1]["messages"], ensure_ascii=False)
    assert "历史压缩摘要" not in contents
    assert "第一轮的背景" in contents
    records = compaction_records(server)
    assert records[-1]["status"] == "rejected_validation"
    assert "empty" in records[-1]["reason"]


def test_a_model_error_is_recorded_and_the_turn_still_answers(start_serve, fake_model):
    server = start(start_serve, fake_model, window=600, summary_script=None)

    def explode(body):
        raise RuntimeError("压缩模型炸了")

    # Every attempt fails (litellm retries a dropped connection), so the whole call gives up.
    fake_model.route("fake-fast", [explode] * 8)
    fake_model.route("fake-chat", [{"content": long_line("第N轮的结论")} for _ in range(3)] + [{"content": "第四轮的结论。"}])
    run_three_turns(server, "s1")

    seen = chat(server, "s1", "第四轮：请继续核对")

    assert "ark.error" not in [event for event, _ in seen]
    records = compaction_records(server)
    assert records[-1]["status"] == "failed"
    assert "Connection error" in records[-1]["reason"]  # the dropped call is named, not hidden
    # The turn answered from the original history: the early turns are still in the request.
    contents = json.dumps(fake_model.requests[-1]["messages"], ensure_ascii=False)
    assert "历史压缩摘要" not in contents
    assert "第一轮的背景" in contents


def test_without_a_context_window_nothing_is_ever_compressed(start_serve, fake_model):
    server = start(start_serve, fake_model, window=None, summary_script=None)
    fake_model.route("fake-chat", [{"content": long_line("第N轮的结论")} for _ in range(4)])
    run_three_turns(server, "s1")

    seen = chat(server, "s1", "第四轮：请继续核对")

    assert "ark.error" not in [event for event, _ in seen]
    # Not one non-streaming request: the small session runs with zero extra model calls.
    assert non_stream_requests(fake_model) == []
    assert compaction_records(server) == []
