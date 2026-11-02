"""Write confirmation over a real `ark serve` /v1 (FakeModel scripts tool_calls, fake external MCP server)."""

import json
import sys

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


def setup(start_serve, fake_model, tmp_path, tools=("write_file", "read_file"), toml_extra="", env=""):
    """Start ark serve with a fake external MCP server named `ext`; returns (server, call_log)."""
    call_log = tmp_path / "calls.jsonl"
    script = tmp_path / "fake_server.py"
    script.write_text(create_fake_server(call_log, list(tools)), encoding="utf-8")
    mcp_json = {"mcpServers": {"ext": {"command": sys.executable, "args": [str(script)]}}}
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + toml_extra,
        env=ENV + env,
        files={"mcp.json": json.dumps(mcp_json)},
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


def decide(server, action_id, decision):
    return httpx2.post(
        f"{server.base}/v1/actions/{action_id}", json={"decision": decision}, headers=server.headers, timeout=30
    )


def test_external_write_pauses_then_approve_runs_tool(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md", content="hi"), {"content": "done"}]
    server, call_log = setup(start_serve, fake_model, tmp_path)

    client, ctx = chat(server)
    seen = []
    with client, ctx as response:
        for event, data in events(response):
            seen.append(event)
            if event == "ark.pending_action":
                assert data["tool_name"] == "mcp__ext__write_file"
                assert data["arguments"] == {"path": "a.md", "content": "hi"}
                assert calls(call_log) == []  # paused: the tool has not run
                assert decide(server, data["action_id"], "approve").status_code == 200
    assert "ark.pending_action" in seen
    assert [c["tool"] for c in calls(call_log)] == ["write_file"]


def run_turn(server, on_pending=None, text="go"):
    """Stream one turn to the end; `on_pending(data)` runs when ark.pending_action arrives."""
    client, ctx = chat(server, text)
    seen = []
    with client, ctx as response:
        for event, data in events(response):
            seen.append((event, data))
            if event == "ark.pending_action" and on_pending:
                on_pending(data)
    return seen


def confirmations(server) -> list[dict]:
    log = server.vault / ".ark" / "agent-runs.jsonl"
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [e for e in entries if e["type"] == "confirmation"]


def test_reject_skips_tool_and_is_logged(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md"), {"content": "ok"}]
    server, call_log = setup(start_serve, fake_model, tmp_path)

    seen = run_turn(server, lambda d: decide(server, d["action_id"], "reject"))

    assert calls(call_log) == []
    results = [d["result"] for e, d in seen if e == "ark.tool_result"]
    assert results == ["User rejected this action"]
    assert [(c["tool_name"], c["result"]) for c in confirmations(server)] == [("mcp__ext__write_file", "reject")]


def test_unknown_and_duplicate_decisions_are_409(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md"), {"content": "ok"}]
    server, call_log = setup(start_serve, fake_model, tmp_path)
    assert decide(server, "no-such-id", "approve").status_code == 409

    statuses = []

    def on_pending(data):
        statuses.append(decide(server, data["action_id"], "approve").status_code)
        statuses.append(decide(server, data["action_id"], "approve").status_code)

    run_turn(server, on_pending)

    assert statuses == [200, 409]
    assert len(calls(call_log)) == 1


def test_expiry_can_be_shortened_by_env_var_and_expired_is_409(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md"), {"content": "ok"}]
    server, call_log = setup(start_serve, fake_model, tmp_path, env="ARK_AGENT_PENDING_EXPIRY_SECONDS=1\n")
    pending = []

    seen = run_turn(server, lambda d: pending.append(d["action_id"]))  # nobody decides

    assert calls(call_log) == []
    assert [d["result"] for e, d in seen if e == "ark.tool_result"] == ["Confirmation expired"]
    assert decide(server, pending[0], "approve").status_code == 409
    assert [(c["tool_name"], c["result"]) for c in confirmations(server)] == [("mcp__ext__write_file", "expired")]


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


def test_auto_approve_pattern_skips_confirmation(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ext__write_file", path="a.md"), {"content": "ok"}]
    server, call_log = setup(start_serve, fake_model, tmp_path, toml_extra='\n[actions]\nauto_approve = ["mcp__ext__write_*"]\n')

    seen = run_turn(server)  # nobody decides: it must not pause

    assert [e for e, _ in seen if e == "ark.pending_action"] == []
    assert [c["tool"] for c in calls(call_log)] == ["write_file"]
    assert confirmations(server) == []


def test_ark_core_tools_never_ask_for_confirmation(start_serve, fake_model, tmp_path):
    fake_model.script = [tool_call("mcp__ark-core__read", path="missing.md"), {"content": "ok"}]
    server, _ = setup(start_serve, fake_model, tmp_path)

    seen = run_turn(server)

    assert [e for e, _ in seen if e == "ark.pending_action"] == []
    assert [d["tool"] for e, d in seen if e == "ark.tool_result"] == ["mcp__ark-core__read"]


def test_several_tool_calls_run_in_order_and_pause_at_first_needing_confirmation(start_serve, fake_model, tmp_path):
    fake_model.script = [
        tool_calls(
            ("mcp__ext__read_file", "c1", {"path": "a.md"}),
            ("mcp__ext__write_file", "c2", {"path": "b.md"}),
            ("mcp__ext__read_file", "c3", {"path": "c.md"}),
        ),
        {"content": "ok"},
    ]
    server, call_log = setup(start_serve, fake_model, tmp_path, toml_extra='\n[actions]\nauto_approve = ["mcp__ext__read_*"]\n')
    at_pause = []

    def on_pending(data):
        at_pause.append((data["tool_name"], [c["tool"] for c in calls(call_log)]))
        decide(server, data["action_id"], "approve")

    run_turn(server, on_pending)

    assert at_pause == [("mcp__ext__write_file", ["read_file"])]
    assert [c["tool"] for c in calls(call_log)] == ["read_file", "write_file", "read_file"]
