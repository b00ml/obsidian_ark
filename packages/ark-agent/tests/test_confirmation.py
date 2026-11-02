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
