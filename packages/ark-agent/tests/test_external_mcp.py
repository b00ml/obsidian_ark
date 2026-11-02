"""Tests for external MCP server connection and confirmation flow."""

import json
import pytest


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
    agent = Agent(config=config, session_id="test-session", vault=vault)

    # Agent should have external_tools attribute (populated after connection)
    assert hasattr(agent, 'external_tools')
    assert hasattr(agent, 'external_mcp')
    assert agent.external_mcp.vault == vault
