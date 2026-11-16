"""Tests for external MCP server connection and confirmation flow."""

import json
import os
import pytest
import sys
from ark_core.server import create_server


@pytest.mark.anyio
async def test_mcp_json_read_at_agent_init(tmp_path):
    """Agent reads mcp.json during initialization."""
    from ark_agent.agent import Agent
    from ark_core.config import load_config

    vault = tmp_path / "vault"
    vault.mkdir()

    # Create ark.toml with agent config
    (vault / "ark.toml").write_text(
        'vault = "."\n\n[model]\nchat = "openai/gpt-4"\nchat_api_base = "http://fake-api.local/v1"\n\n[budget.agent]\nsession_tokens = 10000\ndaily_tokens = 50000\n',
        encoding="utf-8",
    )

    # Create mcp.json with a fake external server
    fake_server_path = tmp_path / "fake_mcp_server.py"
    fake_server_path.write_text('print("fake server")', encoding="utf-8")

    mcp_config = {
        "mcpServers": {
            "test-server": {
                "command": "python",
                "args": [str(fake_server_path)]
            }
        }
    }
    (vault / "mcp.json").write_text(json.dumps(mcp_config), encoding="utf-8")

    # Load config and create agent
    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="test-session", vault=vault, core_server=create_server(config, recover=False))

    # Agent should have external_tools attribute (populated after connection)
    assert hasattr(agent, 'external_tools')
    assert hasattr(agent, 'external_mcp')
    assert agent.external_mcp.vault == vault


@pytest.mark.anyio
async def test_mcp_json_variable_expansion(tmp_path):
    """mcp.json ${VAR} expansion works with environment variables."""
    from ark_agent.external_mcp import read_mcp_config

    vault = tmp_path / "vault"
    vault.mkdir()

    # Set environment variable
    os.environ["TEST_SERVER_PATH"] = "/usr/bin/test-server"

    try:
        # Create mcp.json with variable reference
        mcp_config = {
            "mcpServers": {
                "test-server": {
                    "command": "${TEST_SERVER_PATH}",
                    "args": ["--port", "8080"]
                }
            }
        }
        (vault / "mcp.json").write_text(json.dumps(mcp_config), encoding="utf-8")

        # Read config
        servers = read_mcp_config(vault)

        # Variable should be expanded
        assert "test-server" in servers
        assert servers["test-server"]["command"] == "/usr/bin/test-server"
        assert servers["test-server"]["args"] == ["--port", "8080"]
    finally:
        del os.environ["TEST_SERVER_PATH"]


@pytest.mark.anyio
async def test_mcp_json_skip_server_with_undefined_var(tmp_path):
    """Servers with undefined ${VAR} are skipped."""
    from ark_agent.external_mcp import read_mcp_config

    vault = tmp_path / "vault"
    vault.mkdir()

    # Create mcp.json with undefined variable
    mcp_config = {
        "mcpServers": {
            "bad-server": {
                "command": "${UNDEFINED_VAR}",
                "args": []
            }
        }
    }
    (vault / "mcp.json").write_text(json.dumps(mcp_config), encoding="utf-8")

    # Read config - should return empty dict due to undefined var
    servers = read_mcp_config(vault)

    # Should skip the entire config
    assert servers == {}


@pytest.mark.anyio
async def test_external_server_connection_at_startup(tmp_path):
    """External MCP server connects at Agent startup."""
    from ark_testkit.fake_mcp_server import create_fake_server
    from ark_agent.agent import Agent
    from ark_core.config import load_config

    # Create vault
    vault = tmp_path / "vault"
    vault.mkdir()

    # Create ark.toml
    ark_toml = vault / "ark.toml"
    ark_toml.write_text(
        'vault = "."\n\n[model]\nchat = "openai/gpt-4"\nchat_api_base = "http://fake-api.local/v1"\n\n[budget.agent]\nsession_tokens = 10000\ndaily_tokens = 50000\n',
        encoding="utf-8",
    )

    # Create fake server script
    call_log = tmp_path / "calls.json"
    server_script = create_fake_server(call_log, tools=["external_tool"])
    server_path = tmp_path / "fake_server.py"
    server_path.write_text(server_script, encoding="utf-8")

    # Create mcp.json
    mcp_json = vault / "mcp.json"
    mcp_json.write_text(
        json.dumps({
            "mcpServers": {
                "test-server": {
                    "command": sys.executable,
                    "args": [str(server_path)]
                }
            }
        }),
        encoding="utf-8"
    )

    # Load config and create agent
    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="test", vault=vault, core_server=create_server(config, recover=False))

    # Connect servers using AsyncExitStack (mimics what _run_steps does)
    from contextlib import AsyncExitStack
    async with AsyncExitStack() as stack:
        await agent.external_mcp.connect_servers_in_stack(stack)

        # Check connection succeeded
        assert len(agent.external_mcp.connection_errors) == 0
        assert "test-server" in agent.external_mcp.servers
        assert len(agent.external_mcp.tools) > 0

        # Check tool is available in external_mcp.tools (raw MCP Tool objects)
        tool_names = [t.name for t in agent.external_mcp.tools]
        assert "external_tool" in tool_names


@pytest.mark.anyio
async def test_fake_external_server_records_calls(tmp_path):
    """Fake external MCP server records tool calls to a file."""
    from ark_testkit.fake_mcp_server import create_fake_server
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters, stdio_client

    call_log = tmp_path / "calls.json"
    server_script = create_fake_server(call_log, tools=["test_tool"])

    # Write server script
    server_path = tmp_path / "fake_server.py"
    server_path.write_text(server_script, encoding="utf-8")

    # Run server and call tool using Client correctly
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(server_path)],
        env={}
    )

    async with Client(stdio_client(params)) as client:
        # Call tool
        await client.call_tool("test_tool", {"arg1": "value1"})

        # Check call was recorded
        assert call_log.exists()
        calls = json.loads(call_log.read_text(encoding="utf-8"))
        assert len(calls) == 1
        assert calls[0]["tool"] == "test_tool"
        assert calls[0]["arguments"] == {"arg1": "value1"}
