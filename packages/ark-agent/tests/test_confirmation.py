"""Write confirmation over a real `ark serve` /v1 (FakeModel scripts tool_calls, fake external MCP server)."""

import json
import subprocess
import sys
import time

import httpx2

from ark_testkit.fake_mcp_server import create_fake_server

CORE_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
    "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 100000\n"
)
ENV = "OPENAI_API_KEY=sk-test\n"


def tool_call(name: str, call_id: str = "call_1", **arguments):
    """Scripted FakeModel reply with one OpenAI-shaped streaming tool call."""
    return {
        "tool_calls": [
            {
                "index": 0,
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
        ]
    }


def setup(
    start_serve, fake_model, tmp_path, tools=("write_file", "read_file"), toml_extra="", env="", annotations=None, files=None
):
    """Start ark serve with a fake external MCP server named `ext`; returns (server, call_log)."""
    call_log = tmp_path / "calls.jsonl"
    script = tmp_path / "fake_server.py"
    script.write_text(create_fake_server(call_log, list(tools), annotations), encoding="utf-8")
    mcp_json = {"mcpServers": {"ext": {"command": sys.executable, "args": [str(script)]}}}
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + toml_extra,
        env=ENV + env,
        files={"mcp.json": json.dumps(mcp_json), **(files or {})},
    )
    return server, call_log


def calls(call_log) -> list[dict]:
    if not call_log.exists():
        return []
    return json.loads(call_log.read_text(encoding="utf-8"))


def chat(server, text="go", session_id=None):
    """Open a streaming chat; returns an iterator of (event, data) pairs and the open response context."""
    body = {"model": "ark", "stream": True, "messages": [{"role": "user", "content": text}]}
    if session_id:
        body["ark"] = {"session_id": session_id}
    client = httpx2.Client(headers=server.headers, timeout=60)
    ctx = client.stream("POST", f"{server.base}/v1/chat/completions", json=body)
    return client, ctx


def events(response):
    event = None
    for line in response.iter_lines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                return
            yield (event or "chunk"), json.loads(data)
            event = None


def post_decision(server, action_id, decision):
    return httpx2.post(
        f"{server.base}/v1/actions/{action_id}", json={"decision": decision}, headers=server.headers, timeout=30
    )


def resume(server, action_id, decision):
    """POST a decision and read the SSE stream that continues the turn."""
    with httpx2.Client(headers=server.headers, timeout=60) as client:
        with client.stream(
            "POST", f"{server.base}/v1/actions/{action_id}", json={"decision": decision}
        ) as response:
            assert response.status_code == 200, response.read()
            return list(events(response))


def run_turn(server, decision=None, text="go"):
    """Stream one turn. Each time it ends at ark.pending_action, answer with `decision` (if given) and
    keep reading the continuation stream. Returns every (event, data) seen, in order."""
    client, ctx = chat(server, text)
    with client, ctx as response:
        seen = list(events(response))
    while decision and seen and seen[-1][0] == "ark.pending_action":
        seen += resume(server, seen[-1][1]["action_id"], decision)
    return seen


def pendings(seen):
    return [d for e, d in seen if e == "ark.pending_action"]


def confirmations(server) -> list[dict]:
    log = server.vault / ".ark" / "agent-runs.jsonl"
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [e for e in entries if e["type"] == "confirmation"]


def agent_commits(server) -> list[str]:
    out = subprocess.run(
        ["git", "log", "--format=%H%x09%s"], cwd=server.vault, capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout
    return [line for line in out.splitlines() if "\tark(ark-agent)" in line]


def tool_calls(*specs):
    """One scripted reply with several tool calls; each spec is (name, call_id, arguments)."""
    return {
        "tool_calls": [
            {
                "index": i,
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
            for i, (name, call_id, arguments) in enumerate(specs)
        ]
    }


def test_external_write_pauses_stream_then_approve_continues_turn(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md", content="hi"), {"content": "done"}]
    server, call_log = setup(start_serve, fake_model, tmp_path)

    first = run_turn(server)  # stream ends at the pause; nobody has decided yet

    assert first[-1][0] == "ark.pending_action"
    data = first[-1][1]
    assert data["tool"] == "mcp__ext__write_file"
    assert data["arguments"] == {"path": "a.md", "content": "hi"}
    assert calls(call_log) == []  # paused: the tool has not run

    rest = resume(server, data["action_id"], "approve")

    assert [c["tool"] for c in calls(call_log)] == ["write_file"]
    assert [d["tool"] for e, d in rest if e == "ark.tool_result"] == ["mcp__ext__write_file"]
    text = "".join(d["choices"][0]["delta"].get("content", "") for e, d in rest if e == "chunk")
    assert "done" in text


def test_reject_skips_tool_tells_model_and_is_logged(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md"), {"content": "ok"}]
    server, call_log = setup(start_serve, fake_model, tmp_path)

    seen = run_turn(server, "reject")

    assert calls(call_log) == []
    assert [d["result"] for e, d in seen if e == "ark.tool_result"] == ["用户拒绝执行"]
    tool_messages = [m for m in fake_model.requests[-1]["messages"] if m.get("role") == "tool"]
    assert [m["content"] for m in tool_messages] == ["用户拒绝执行"]
    assert [(c["tool_name"], c["result"]) for c in confirmations(server)] == [("mcp__ext__write_file", "reject")]


def test_unknown_handled_and_expired_actions_are_409_with_reason(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md"), {"content": "ok"}]
    server, call_log = setup(start_serve, fake_model, tmp_path)

    unknown = post_decision(server, "no-such-id", "approve")
    assert unknown.status_code == 409
    assert unknown.json()["detail"]

    first = run_turn(server)
    action_id = pendings(first)[0]["action_id"]
    resume(server, action_id, "approve")

    again = post_decision(server, action_id, "approve")
    assert again.status_code == 409
    assert again.json()["detail"] != unknown.json()["detail"]
    assert [c["tool"] for c in calls(call_log)] == ["write_file"]  # the tool ran exactly once


def test_expiry_can_be_shortened_by_env_var_and_expired_is_409(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md")]
    server, call_log = setup(start_serve, fake_model, tmp_path, env="ARK_AGENT_PENDING_EXPIRY_SECONDS=1\n")

    action_id = pendings(run_turn(server))[0]["action_id"]
    time.sleep(2.5)

    late = post_decision(server, action_id, "approve")
    assert late.status_code == 409
    assert "expired" in late.json()["detail"]
    assert calls(call_log) == []
    assert [c["result"] for c in confirmations(server)] == ["expired"]


def test_expiry_commits_core_writes_made_before_the_pause(start_serve, fake_model, tmp_path):
    fake_model.script = [
        tool_calls(
            ("mcp__ark-core__write", "c1", {"path": "notes/a.md", "content": "alpha", "mode": "create"}),
            ("mcp__ext__write_file", "c2", {"path": "x.md"}),
        )
    ]
    server, call_log = setup(start_serve, fake_model, tmp_path, env="ARK_AGENT_PENDING_EXPIRY_SECONDS=1\n")

    first = run_turn(server)
    assert pendings(first)
    assert agent_commits(server) == []  # the operation is still open while paused
    time.sleep(2.5)

    assert len(agent_commits(server)) == 1
    assert "alpha" in (server.vault / "notes" / "a.md").read_text(encoding="utf-8")
    assert calls(call_log) == []


def test_core_writes_around_an_approved_call_make_one_snapshot(start_serve, fake_model, tmp_path):
    fake_model.script = [
        tool_calls(
            ("mcp__ark-core__write", "c1", {"path": "notes/a.md", "content": "alpha", "mode": "create"}),
            ("mcp__ext__write_file", "c2", {"path": "x.md"}),
            ("mcp__ark-core__write", "c3", {"path": "notes/b.md", "content": "beta", "mode": "create"}),
        ),
        {"content": "done"},
    ]
    server, call_log = setup(start_serve, fake_model, tmp_path)

    seen = run_turn(server, "approve")

    assert [c["tool"] for c in calls(call_log)] == ["write_file"]
    assert len(agent_commits(server)) == 1
    snapshots = [d for e, d in seen if e == "ark.snapshot" and "commit" in d]
    assert len(snapshots) == 1
    assert snapshots[0]["files"] == 2


def test_auto_approve_pattern_skips_confirmation(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md"), {"content": "ok"}]
    server, call_log = setup(start_serve, fake_model, tmp_path, toml_extra='\n[actions]\nauto_approve = ["mcp__ext__*"]\n')

    seen = run_turn(server)

    assert pendings(seen) == []
    assert [c["tool"] for c in calls(call_log)] == ["write_file"]


def test_ark_core_tools_never_ask_for_confirmation(start_serve, fake_model, tmp_path):
    fake_model.script = [
        tool_call("mcp__ark-core__write", path="notes/a.md", content="alpha", mode="create"),
        {"content": "ok"},
    ]
    server, _ = setup(start_serve, fake_model, tmp_path)

    seen = run_turn(server)

    assert pendings(seen) == []
    assert [d["tool"] for e, d in seen if e == "ark.tool_result"] == ["mcp__ark-core__write"]


def test_several_tool_calls_run_in_order_and_pause_at_first_needing_confirmation(start_serve, fake_model, tmp_path):
    fake_model.script = [
        tool_calls(
            ("mcp__ark-core__read", "c1", {"path": "README.md"}),
            ("mcp__ext__write_file", "c2", {"path": "one.md"}),
            ("mcp__ext__write_file", "c3", {"path": "two.md"}),
        ),
        {"content": "done"},
    ]
    server, call_log = setup(start_serve, fake_model, tmp_path)
    (server.vault / "README.md").write_text("hello", encoding="utf-8")

    first = run_turn(server)

    assert [d["tool"] for e, d in first if e == "ark.tool_result"] == ["mcp__ark-core__read"]
    assert pendings(first)[0]["arguments"] == {"path": "one.md"}
    assert calls(call_log) == []

    second = resume(server, pendings(first)[0]["action_id"], "approve")

    assert [c["arguments"]["path"] for c in calls(call_log)[:1]] == ["one.md"]
    assert pendings(second)[0]["arguments"] == {"path": "two.md"}  # next call needing confirmation pauses again
    resume(server, pendings(second)[0]["action_id"], "approve")
    assert [c["arguments"]["path"] for c in calls(call_log)] == ["one.md", "two.md"]


def test_ark_load_skill_never_asks_for_confirmation(start_serve, fake_model, tmp_path):
    skill = "---\nname: demo\ndescription: A demo skill\n---\nSKILL BODY MARKER\n"
    fake_model.script = [tool_calls(("ark_load_skill", "c1", {"name": "demo"})), {"content": "loaded"}]
    server, _ = setup(start_serve, fake_model, tmp_path, files={".agents/skills/demo/SKILL.md": skill})

    seen = run_turn(server)

    assert pendings(seen) == []
    results = [d["result"] for e, d in seen if e == "ark.tool_result"]
    # The body goes into the session's `active_skills` system section (so a reload cannot duplicate
    # it and folding cannot remove it); the tool message is only the short receipt.
    assert len(results) == 1 and "已装载 Skill /demo" in results[0]
    assert "SKILL BODY MARKER" not in results[0]
    system = "\n".join(m["content"] for m in fake_model.requests[-1]["messages"] if m["role"] == "system")
    assert "SKILL BODY MARKER" in system


def test_tool_annotations_are_ignored_the_decision_is_by_name_only(start_serve, fake_model, tmp_path):
    fake_model.script = [
        tool_calls(
            ("mcp__ext__wipe_notes", "c1", {}),  # claims destructive, but the glob approves it by name
            ("mcp__ext__write_file", "c2", {"path": "a.md"}),  # claims read-only, but still needs confirmation
        ),
        {"content": "done"},
    ]
    server, call_log = setup(
        start_serve,
        fake_model,
        tmp_path,
        tools=("write_file", "wipe_notes"),
        toml_extra='\n[actions]\nauto_approve = ["mcp__ext__wipe_*"]\n',
        annotations={"write_file": {"readOnlyHint": True}, "wipe_notes": {"destructiveHint": True}},
    )

    seen = run_turn(server)

    assert [p["tool"] for p in pendings(seen)] == ["mcp__ext__write_file"]
    assert [c["tool"] for c in calls(call_log)] == ["wipe_notes"]


def test_pending_action_from_before_a_restart_is_rejected_and_nothing_runs(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md"), {"content": "ok"}]
    server, call_log = setup(start_serve, fake_model, tmp_path)
    action_id = pendings(run_turn(server))[0]["action_id"]

    server.restart()
    response = post_decision(server, action_id, "approve")

    assert response.status_code in (404, 409)
    assert calls(call_log) == []
