"""Pre-first-delta failover over a real `ark serve`: the user never sees a broken step.

The panel's view is the SSE stream; the trajectory's view is `.ark/traces/`. Both must
agree that a transient failure (503, 429, an empty reply) before the first byte silently
hands the step to the next candidate in `[model] fallbacks`, and that a stream breaking
after the first byte is never replayed over what the user already read.
"""

import json

import httpx

from test_confirmation import ENV, events

FAILOVER_TOML = """[model]
chat = "openai/fake-chat"
chat_api_base = "{api_base}"
fallbacks = ["openai/fake-backup"]

[budget.agent]
session_tokens = 100000
daily_tokens = 100000
"""


def start(start_serve, fake_model, *, chat_script, backup_script):
    fake_model.route("fake-chat", chat_script)
    fake_model.route("fake-backup", backup_script)
    return start_serve(toml=FAILOVER_TOML.format(api_base=fake_model.api_base), env=ENV)


def turn(server, text="hi"):
    """One streamed turn; returns (joined answer text, [(event, data), ...])."""
    body = {"model": "ark", "stream": True, "messages": [{"role": "user", "content": text}]}
    seen = []
    with httpx.Client(headers=server.headers, timeout=60) as client:
        with client.stream("POST", f"{server.base}/v1/chat/completions", json=body) as response:
            assert response.status_code == 200
            for event, data in events(response):
                seen.append((event, data))
    deltas = [d["choices"][0]["delta"].get("content", "") for e, d in seen if e == "chunk" and d.get("choices")]
    return "".join(deltas), seen


def trace(server) -> dict:
    (path,) = sorted((server.vault / ".ark" / "traces").rglob("*.json"))
    return json.loads(path.read_text(encoding="utf-8"))


def failover_events(seen) -> list[dict]:
    return [data for event, data in seen if event == "ark.failover"]


def snapshot(seen) -> dict:
    (data,) = [d for e, d in seen if e == "ark.snapshot"]
    return data


def test_a_503_before_the_first_byte_switches_to_the_fallback_invisibly(start_serve, fake_model):
    server = start(
        start_serve,
        fake_model,
        chat_script=[{"status": 503}],
        backup_script=[{"content": "BACKUP-ANSWER", "usage": {"prompt_tokens": 7, "completion_tokens": 3}}],
    )

    text, seen = turn(server)

    assert text == "BACKUP-ANSWER"
    (switch,) = failover_events(seen)
    assert switch["failed_model"] == "openai/fake-chat"
    assert switch["category"] == "upstream"
    assert switch["next_model"] == "openai/fake-backup"
    assert [r["model"] for r in fake_model.requests] == ["fake-chat", "fake-backup"]
    # usage only from the call that actually served
    assert snapshot(seen)["usage"] == {"prompt": 7, "completion": 3}


def test_the_trajectory_records_the_switch_and_the_serving_model(start_serve, fake_model):
    server = start(start_serve, fake_model, chat_script=[{"status": 503}], backup_script=[{"content": "ok"}])

    turn(server)

    doc = trace(server)
    (record,) = doc["failovers"]
    assert record["failed_model"] == "openai/fake-chat"
    assert record["category"] == "upstream"
    assert record["next_model"] == "openai/fake-backup"
    assert record["detail"]
    assert doc["steps"][0]["model"] == "openai/fake-backup"
    # the trace still answers "which model was this turn routed to" from ticket 01
    assert doc["model"]["name"] == "openai/fake-chat"


def test_a_429_is_recorded_as_rate_limit(start_serve, fake_model):
    server = start(start_serve, fake_model, chat_script=[{"status": 429}], backup_script=[{"content": "ok"}])

    _, seen = turn(server)

    (switch,) = failover_events(seen)
    assert switch["category"] == "rate_limit"


def test_an_empty_reply_switches_to_the_next_candidate(start_serve, fake_model):
    server = start(start_serve, fake_model, chat_script=[{"empty": True}], backup_script=[{"content": "REAL-ANSWER"}])

    text, seen = turn(server)

    assert text == "REAL-ANSWER"
    (switch,) = failover_events(seen)
    assert switch["category"] == "empty"


def test_an_empty_reply_that_reported_usage_is_still_charged(start_serve, fake_model):
    server = start(
        start_serve,
        fake_model,
        chat_script=[{"empty": True, "usage": {"prompt_tokens": 5, "completion_tokens": 1}}],
        backup_script=[{"content": "ok", "usage": {"prompt_tokens": 2, "completion_tokens": 2}}],
    )

    _, seen = turn(server)

    assert snapshot(seen)["usage"] == {"prompt": 7, "completion": 3}


def test_a_break_after_the_first_byte_is_never_replayed(start_serve, fake_model):
    server = start(
        start_serve,
        fake_model,
        chat_script=[{"content": "hello world", "break_with": 503}],
        backup_script=[{"content": "REPLAYED-ANSWER"}],
    )

    text, seen = turn(server)

    # the fallback was never asked, the failover gate stayed shut, the user saw exactly
    # the prefix that arrived before the break, and the loop's error path took over
    assert [r["model"] for r in fake_model.requests] == ["fake-chat"]
    assert failover_events(seen) == []
    assert text == "hello world"
    (error,) = [d for e, d in seen if e == "ark.error"]
    assert error["category"] == "model"
    assert "503" in error["message"] or "MidStream" in error["message"] or "error" in error["message"]


def test_an_auth_error_stops_the_chain_without_retrying(start_serve, fake_model):
    server = start(start_serve, fake_model, chat_script=[{"status": 401}], backup_script=[{"content": "REPLAY"}])

    _, seen = turn(server)

    assert [r["model"] for r in fake_model.requests] == ["fake-chat"]
    assert failover_events(seen) == []
    (error,) = [d for e, d in seen if e == "ark.error"]
    assert "auth" in error["message"]


def test_an_exhausted_chain_reports_every_attempt(start_serve, fake_model):
    server = start(
        start_serve,
        fake_model,
        chat_script=[{"status": 503}],
        backup_script=[{"empty": True}],
    )

    _, seen = turn(server)

    (switch,) = failover_events(seen)
    assert switch["next_model"] == "openai/fake-backup"
    (error,) = [d for e, d in seen if e == "ark.error"]
    assert "fake-chat" in error["message"] and "fake-backup" in error["message"]
    assert "empty" in error["message"]


def test_a_tool_call_step_survives_a_primary_failure(start_serve, fake_model):
    """Failover covers tool-call steps too: the backup's tool call runs, then its answer."""
    from test_confirmation import tool_call

    server = start(
        start_serve,
        fake_model,
        chat_script=[{"status": 503}, {"content": "done"}],
        backup_script=[tool_call("mcp__ark-core__read", path="note.md")],
    )
    (server.vault / "note.md").write_text("# note\n", encoding="utf-8")

    text, seen = turn(server)

    assert text == "done"
    (switch,) = failover_events(seen)
    assert switch["category"] == "upstream"
    # the tool step went to the backup; the next step rebuilds the chain from the primary
    assert [r["model"] for r in fake_model.requests] == ["fake-chat", "fake-backup", "fake-chat"]


# -------------------------------------------------- think blocks mixed into the content

MONOLOGUE = "内心独白不要展示"


def test_a_think_block_mixed_into_content_never_reaches_the_bubble(start_serve, fake_model):
    """The reply text carries `<think>...</think>` with both tags cut across chunk
    boundaries: the bubble text is clean, the monologue rides the reasoning channel,
    and the trajectory's reasoning records what was separated."""
    server = start(
        start_serve,
        fake_model,
        chat_script=[{"content_chunks": ["<thi", f"nk>{MONOLOGUE}</thi", "nk>正式", "答案"]}],
        backup_script=[{"content": "UNUSED"}],
    )

    text, seen = turn(server)

    assert text == "正式答案"
    assert "<think" not in text and MONOLOGUE not in text
    monologue = "".join(
        d["choices"][0]["delta"].get("reasoning_content") or ""
        for e, d in seen
        if e == "chunk" and d.get("choices")
    )
    assert MONOLOGUE in monologue
    doc = trace(server)
    (step,) = doc["steps"]
    assert step["text"] == "正式答案"
    assert MONOLOGUE in step["reasoning"]


def test_a_pure_think_stream_is_empty_and_switches_to_the_fallback(start_serve, fake_model):
    """A stream that is all monologue says nothing business: the gate stays shut, the
    empty reply hands the step to the fallback, and no think text ever reaches the user."""
    server = start(
        start_serve,
        fake_model,
        chat_script=[{"content_chunks": ["<thi", f"nk>{MONOLOGUE}</th", "ink>"]}],
        backup_script=[{"content": "REAL-ANSWER"}],
    )

    text, seen = turn(server)

    assert text == "REAL-ANSWER"
    assert MONOLOGUE not in text
    (switch,) = failover_events(seen)
    assert switch["category"] == "empty"
    assert switch["failed_model"] == "openai/fake-chat"
    assert [r["model"] for r in fake_model.requests] == ["fake-chat", "fake-backup"]
