"""Approval notes (`reason`) and mid-turn steers, over a real `ark serve`.

A decision can carry a note. A reject note travels back to the model as the tool receipt, so it
can fix the arguments and resubmit; an approve note never touches the arguments the user approved
- it is appended to the tool's own receipt afterwards, for the steps that follow. Without a note
(or with a blank one) everything behaves exactly as before.

A steer is a user interjection queued on the session's active turn: the loop drains the queue
after the current tool batch settles and before the next model request, as `role: "user"` in the
conversation and the session history, with an `ark.steer` event on the wire and an entry in the
trace. A turn the model was about to close anyway merges a queued steer and continues within the
usual step and budget guards. With no active turn there is nothing to steer, and the endpoint
says so with 409.

The fault seams are the documented ones: `create_fake_server` with a per-tool sleep (the steer has
to land while a tool is mid-call) and a scripted `FakeModel` (its `.requests` are what the model
actually received).
"""

import json
import sys
import threading

import httpx2
from ark_testkit.fake_mcp_server import create_fake_server
from test_confirmation import (
    CORE_TOML,
    ENV,
    calls,
    chat,
    confirmations,
    events,
    run_turn,
    setup,
    tool_call,
)

STEER_TEXT = "先别发，改走归档流程"
NOTE_TEXT = "发送后请抄送一份给档案"
REJECT_REASON = "收件人错了，改成张三再提"


def resume(server, action_id, decision, reason=None):
    """POST a decision (with its optional note) and read the continuation stream."""
    body = {"decision": decision}
    if reason is not None:
        body["reason"] = reason
    with httpx2.Client(headers=server.headers, timeout=60) as client:
        with client.stream("POST", f"{server.base}/v1/actions/{action_id}", json=body) as response:
            assert response.status_code == 200, response.read()
            return list(events(response))


def steer(server, session_id, message):
    return httpx2.post(
        f"{server.base}/v1/sessions/{session_id}/steer",
        json={"message": message},
        headers=server.headers,
        timeout=30,
    )


def run_reason_turn(server, decision, reason, followup="approve"):
    """One turn that pauses once, decided with `reason`; later pauses get plain `followup`."""
    client, ctx = chat(server, "go")
    with client, ctx as response:
        seen = list(events(response))
    assert seen and seen[-1][0] == "ark.pending_action"
    seen += resume(server, seen[-1][1]["action_id"], decision, reason)
    while seen[-1][0] == "ark.pending_action":
        seen += resume(server, seen[-1][1]["action_id"], followup)
    return seen


def tool_messages(request) -> list[str]:
    return [m["content"] for m in request["messages"] if m.get("role") == "tool"]


def user_texts(request) -> list[str]:
    return [str(m.get("content", "")) for m in request["messages"] if m.get("role") == "user"]


def results(seen) -> list[str]:
    return [d["result"] for e, d in seen if e == "ark.tool_result"]


def latest_trace(server) -> dict:
    traces = sorted((server.vault / ".ark" / "traces").rglob("*.json"))
    assert traces, "no trace was written"
    return json.loads(traces[-1].read_text(encoding="utf-8"))


def start_slow_ext(start_serve, fake_model, tmp_path):
    """Serve with an auto-approved `ext.slow_tool` that stalls 3 seconds per call."""
    call_log = tmp_path / "calls.jsonl"
    script = tmp_path / "fake_server.py"
    script.write_text(
        create_fake_server(call_log, ["slow_tool"], sleep={"slow_tool": 3.0}), encoding="utf-8"
    )
    mcp_json = {"mcpServers": {"ext": {"command": sys.executable, "args": [str(script)]}}}
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base)
        + '\n[actions]\nauto_approve = ["mcp__ext__*"]\n',
        env=ENV,
        files={"mcp.json": json.dumps(mcp_json)},
    )
    return server, call_log


# --------------------------------------------------------------------- reason


def test_reject_with_reason_sends_it_to_the_model_and_the_model_resubmits(start_serve, fake_model, tmp_path):
    fake_model.script = [
        tool_call("mcp__ext__write_file", path="a.md", content="hi"),
        tool_call("mcp__ext__write_file", path="b.md", content="hi"),
        {"content": "done"},
    ]
    server, call_log = setup(start_serve, fake_model, tmp_path)

    seen = run_reason_turn(server, "reject", REJECT_REASON)

    # The refused call never ran; the resubmitted one did, with the corrected arguments.
    assert [c["arguments"].get("path") for c in calls(call_log)] == ["b.md"]
    # The model's next request carries the user's reason, with guidance on what to do with it.
    texts = tool_messages(fake_model.requests[1])
    assert any(REJECT_REASON in text for text in texts)
    assert any("修正" in text or "停止" in text for text in texts)
    # The tool result event the client saw carries the reason too.
    assert any(REJECT_REASON in text for text in results(seen))
    # The decision and its note are on the run log and in the trace.
    assert ("reject", REJECT_REASON) in [(c["result"], c.get("reason")) for c in confirmations(server)]
    trace = latest_trace(server)
    assert any(
        c["decision"] == "reject" and c.get("reason") == REJECT_REASON
        for c in trace["confirmations"]
    )


def test_approve_with_reason_keeps_the_original_arguments_and_appends_the_note(start_serve, fake_model, tmp_path):
    fake_model.script = [
        tool_call("mcp__ext__write_file", path="a.md", content="hi"),
        {"content": "done"},
    ]
    server, call_log = setup(start_serve, fake_model, tmp_path)

    seen = run_reason_turn(server, "approve", NOTE_TEXT)

    # The tool ran exactly once, with the arguments the user approved - the note may not touch them.
    assert len(calls(call_log)) == 1
    assert calls(call_log)[0]["arguments"] == {"path": "a.md", "content": "hi"}
    # The note is appended to the receipt's tail, on the wire and in the model's next request.
    assert results(seen)[-1].endswith(f"\n\n[用户批准附言]：{NOTE_TEXT}")
    assert any(f"[用户批准附言]：{NOTE_TEXT}" in text for text in tool_messages(fake_model.requests[-1]))
    assert ("approve", NOTE_TEXT) in [(c["result"], c.get("reason")) for c in confirmations(server)]


def test_blank_reason_is_treated_as_no_reason(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md"), {"content": "ok"}]
    server, call_log = setup(start_serve, fake_model, tmp_path)

    seen = run_reason_turn(server, "reject", "   \n\t ")

    assert results(seen) == ["用户拒绝执行"]
    assert calls(call_log) == []
    assert [c.get("reason") for c in confirmations(server)] == [None]


def test_decision_without_reason_keeps_the_old_wire_format(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md"), {"content": "ok"}]
    server, call_log = setup(start_serve, fake_model, tmp_path)

    seen = run_turn(server, "approve")

    assert results(seen) == ["Fake result from write_file"]
    assert calls(call_log)[0]["arguments"] == {"path": "a.md"}
    assert [c.get("reason") for c in confirmations(server)] == [None]


# ---------------------------------------------------------------------- steer


def test_steer_during_a_slow_tool_joins_before_the_next_model_request(start_serve, fake_model, tmp_path):
    fake_model.script = [
        tool_call("mcp__ext__slow_tool", path="a.md"),
        {"content": "done"},
    ]
    server, call_log = start_slow_ext(start_serve, fake_model, tmp_path)

    client, ctx = chat(server, "go")
    with client, ctx as response:
        seen = []
        steered = False
        for pair in events(response):
            seen.append(pair)
            # The tool is stalled server-side right after `ark.tool_call`: steer from here.
            if pair[0] == "ark.tool_call" and not steered:
                session_id = next(d["session_id"] for e, d in seen if e == "ark.session")
                posted = steer(server, session_id, STEER_TEXT)
                assert posted.status_code == 200, posted.read()
                assert posted.json()["status"] == "queued"
                steered = True

    assert [c["tool"] for c in calls(call_log)] == ["slow_tool"]  # the tool itself ran once
    steered_events = [d for e, d in seen if e == "ark.steer"]
    assert len(steered_events) == 1 and steered_events[0]["message"] == STEER_TEXT
    # The next model request carries the interjection as a user message; the first did not.
    assert [STEER_TEXT] == [t for t in user_texts(fake_model.requests[1]) if STEER_TEXT in t]
    assert not any(STEER_TEXT in t for t in user_texts(fake_model.requests[0]))
    # The trace records the interjection alongside the turn that consumed it.
    trace = latest_trace(server)
    assert any(s["message"] == STEER_TEXT for s in trace.get("steers", []))


def test_steer_arriving_while_the_model_answers_still_reaches_it(start_serve, fake_model, tmp_path):
    gate = threading.Event()

    def blocked(body):
        gate.wait(15)
        return {"content": "answer"}

    fake_model.script = [
        tool_call("mcp__ext__slow_tool", path="a.md"),
        blocked,
        {"content": "final"},
    ]
    server, call_log = start_slow_ext(start_serve, fake_model, tmp_path)

    client, ctx = chat(server, "go")
    with client, ctx as response:
        seen = []
        steered = False
        for pair in events(response):
            seen.append(pair)
            # The batch has settled and the model is mid-answer with no tool calls: a steer now
            # must not be dropped just because the turn was about to close.
            if pair[0] == "ark.tool_result" and not steered:
                session_id = next(d["session_id"] for e, d in seen if e == "ark.session")
                posted = steer(server, session_id, STEER_TEXT)
                assert posted.status_code == 200, posted.read()
                gate.set()
                steered = True

    steered_events = [d for e, d in seen if e == "ark.steer"]
    assert len(steered_events) == 1 and steered_events[0]["message"] == STEER_TEXT
    answer = "".join(d["choices"][0]["delta"].get("content", "") for e, d in seen if e == "chunk")
    assert "answer" in answer and "final" in answer
    # The model saw the steer only on the request after its first answer.
    assert any(STEER_TEXT in t for t in user_texts(fake_model.requests[-1]))
    assert not any(STEER_TEXT in t for t in user_texts(fake_model.requests[-2]))


def test_steer_to_a_session_without_an_active_turn_is_409(start_serve, fake_model, tmp_path):
    fake_model.script = [{"content": "done"}]
    server, _ = start_slow_ext(start_serve, fake_model, tmp_path)

    unknown = steer(server, "no-such-session", "hello")
    assert unknown.status_code == 409
    assert unknown.json()["detail"]

    client, ctx = chat(server, "go")
    with client, ctx as response:
        seen = list(events(response))
    session_id = next(d["session_id"] for e, d in seen if e == "ark.session")

    after = steer(server, session_id, "too late")
    assert after.status_code == 409


def test_steer_rejects_an_empty_message(start_serve, fake_model, tmp_path):
    fake_model.script = [{"content": "done"}]
    server, _ = start_slow_ext(start_serve, fake_model, tmp_path)

    for message in ("", "   \n"):
        response = steer(server, "whatever", message)
        assert response.status_code == 400, (message, response.status_code)
