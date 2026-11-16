"""Tests for external MCP server connection failure handling."""

import pytest
import sys
from ark_core.server import create_server


@pytest.mark.anyio
async def test_connection_failure_does_not_block_other_servers(tmp_path):
    """When one server fails to connect, other servers still work."""
    from ark_agent.agent import Agent
    from ark_core.config import load_config
    from ark_testkit.fake_mcp_server import create_fake_server
    import json

    vault = tmp_path / "vault"
    vault.mkdir()

    # Create ark.toml
    (vault / "ark.toml").write_text(
        'vault = "."\n\n[model]\nchat = "openai/gpt-4"\nchat_api_base = "http://fake-api.local/v1"\n\n[budget.agent]\nsession_tokens = 10000\ndaily_tokens = 50000\n',
        encoding="utf-8"
    )

    # Create fake server that works
    call_log = tmp_path / "calls.json"
    server_script = create_fake_server(call_log, tools=["good_tool"])
    good_server_path = tmp_path / "good_server.py"
    good_server_path.write_text(server_script, encoding="utf-8")

    # Create mcp.json with one broken server and one working server
    (vault / "mcp.json").write_text(
        json.dumps({
            "mcpServers": {
                "broken-server": {
                    "command": "/nonexistent/command",
                    "args": []
                },
                "good-server": {
                    "command": sys.executable,
                    "args": [str(good_server_path)]
                }
            }
        }),
        encoding="utf-8"
    )

    # Load config and create agent
    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="test", vault=vault, core_server=create_server(config, recover=False))

    # Connect servers
    from contextlib import AsyncExitStack
    async with AsyncExitStack() as stack:
        await agent.external_mcp.connect_servers_in_stack(stack)

        # Check broken server recorded error
        assert "broken-server" in agent.external_mcp.connection_errors
        assert len(agent.external_mcp.connection_errors["broken-server"]) > 0

        # Check good server still connected
        assert "good-server" in agent.external_mcp.servers
        assert len(agent.external_mcp.tools) > 0
        tool_names = [t.name for t in agent.external_mcp.tools]
        assert "good_tool" in tool_names


@pytest.mark.anyio
async def test_get_models_reports_connection_errors(tmp_path):
    """GET /v1/models includes external MCP connection errors."""
    from ark_agent.sessions import SessionManager
    from ark_agent.usage import UsageTracker
    from ark_agent.v1 import create_router
    from ark_core.config import load_config
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import json

    vault = tmp_path / "vault"
    vault.mkdir()

    # Create ark.toml
    (vault / "ark.toml").write_text(
        'vault = "."\n\n[model]\nchat = "openai/gpt-4"\nchat_api_base = "http://fake-api.local/v1"\n\n[budget.agent]\nsession_tokens = 10000\ndaily_tokens = 50000\n',
        encoding="utf-8"
    )

    # Create mcp.json with a broken server
    (vault / "mcp.json").write_text(
        json.dumps({
            "mcpServers": {
                "broken-server": {
                    "command": "/nonexistent/command",
                    "args": []
                }
            }
        }),
        encoding="utf-8"
    )

    # Set up FastAPI app
    config = load_config(vault / "ark.toml")
    session_manager = SessionManager(config, vault, timeout_minutes=30, core_server=create_server(config, recover=False))
    usage_tracker = UsageTracker(vault)
    router = create_router(config, session_manager, usage_tracker)

    app = FastAPI()
    app.include_router(router)

    # Make request to /v1/models
    client = TestClient(app)
    response = client.get("/v1/models")

    assert response.status_code == 200
    data = response.json()

    # Check external_mcp_errors field exists
    assert "external_mcp_errors" in data
    assert "broken-server" in data["external_mcp_errors"]
    assert len(data["external_mcp_errors"]["broken-server"]) > 0
