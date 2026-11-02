"""mcp.json handling over a real `ark serve` /v1 (fake external MCP server in ark-testkit)."""

import json
import sys

import httpx2

from ark_testkit.fake_mcp_server import create_fake_server

CORE_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
    "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 100000\n"
    '\n[actions]\nauto_approve = ["mcp__ext__*"]\n'
)
ENV = "OPENAI_API_KEY=sk-test\n"


def start(start_serve, fake_model, tmp_path, servers: dict, env: str = ""):
    """Start ark serve with the given mcpServers; `{script}` in args is the fake server script."""
    call_log = tmp_path / "calls.jsonl"
    script = tmp_path / "fake_server.py"
    script.write_text(create_fake_server(call_log, ["read_file"]), encoding="utf-8")
    text = json.dumps({"mcpServers": servers}).replace("{script}", script.as_posix())
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base),
        env=ENV + env,
        files={"mcp.json": text},
    )
    return server, call_log


def ext_server():
    return {"command": sys.executable, "args": ["{script}"]}


def models(server) -> dict:
    response = httpx2.get(f"{server.base}/v1/models", headers=server.headers, timeout=60)
    assert response.status_code == 200
    return response.json()


def call_ext_tool(server, fake_model, call_log) -> list[dict]:
    """Run one turn whose model calls mcp__ext__read_file; returns the calls the fake server saw."""
    fake_model.script = [
        {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "mcp__ext__read_file", "arguments": json.dumps({"path": "a.md"})},
                }
            ]
        },
        {"content": "ok"},
    ]
    body = {"model": "ark", "stream": True, "messages": [{"role": "user", "content": "go"}]}
    with httpx2.Client(headers=server.headers, timeout=60) as client:
        with client.stream("POST", f"{server.base}/v1/chat/completions", json=body) as response:
            assert response.status_code == 200
            for _ in response.iter_lines():
                pass
    return json.loads(call_log.read_text(encoding="utf-8")) if call_log.exists() else []


def test_ark_core_entry_in_mcp_json_is_ignored(start_serve, fake_model, tmp_path):
    servers = {"ark-core": {"command": "definitely-not-a-command"}, "ext": ext_server()}
    server, call_log = start(start_serve, fake_model, tmp_path, servers)

    assert models(server)["external_mcp_errors"] == {}
    assert [c["tool"] for c in call_ext_tool(server, fake_model, call_log)] == ["read_file"]


def test_undefined_variable_skips_only_that_server_and_is_logged(start_serve, fake_model, tmp_path):
    servers = {
        "ext": ext_server(),
        "gone": {"command": "${ARK_TEST_UNDEFINED_VAR}", "args": []},
    }
    server, call_log = start(start_serve, fake_model, tmp_path, servers)

    assert models(server)["external_mcp_errors"] == {}  # skipped, not a connection failure
    assert [c["tool"] for c in call_ext_tool(server, fake_model, call_log)] == ["read_file"]
    log = server.log.read_text(encoding="utf-8", errors="replace")
    assert "gone" in log and "ARK_TEST_UNDEFINED_VAR" in log


def test_variables_expand_from_the_vault_env(start_serve, fake_model, tmp_path):
    script = tmp_path / "fake_server.py"
    servers = {"ext": {"command": sys.executable, "args": ["${ARK_TEST_FAKE_SERVER}"]}}
    server, call_log = start(
        start_serve, fake_model, tmp_path, servers, env=f"ARK_TEST_FAKE_SERVER={script.as_posix()}\n"
    )

    assert [c["tool"] for c in call_ext_tool(server, fake_model, call_log)] == ["read_file"]


def test_failing_server_is_isolated_and_listed_by_models(start_serve, fake_model, tmp_path):
    servers = {"broken": {"command": "definitely-not-a-command"}, "ext": ext_server()}
    server, call_log = start(start_serve, fake_model, tmp_path, servers)

    errors = models(server)["external_mcp_errors"]
    assert list(errors) == ["broken"]
    assert [c["tool"] for c in call_ext_tool(server, fake_model, call_log)] == ["read_file"]
