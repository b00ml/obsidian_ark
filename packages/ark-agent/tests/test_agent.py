"""Tests for the agent loop."""


import pytest
from ark_core.server import create_server


@pytest.mark.anyio
async def test_agent_creates_session_and_tracks_state(tmp_path):
    """Agent initializes with config and session ID, tracks basic state."""
    from ark_agent.agent import Agent
    from ark_core.config import load_config

    # Create minimal vault with ark.toml
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "ark.toml").write_text(
        'vault = "."\n\n[model]\nchat = "openai/gpt-4"\nchat_api_base = "http://fake-api.local/v1"\n\n[budget.agent]\nsession_tokens = 10000\ndaily_tokens = 50000\n',
        encoding="utf-8",
    )

    # Load config and create agent
    config = load_config(vault / "ark.toml")
    agent = Agent(config=config, session_id="test-session", vault=vault, core_server=create_server(config, recover=False))

    # Agent should track session_id and config
    assert agent.session_id == "test-session"
    assert agent.config.chat_model == "openai/gpt-4"
    assert agent.config.chat_api_base == "http://fake-api.local/v1"
    assert agent.config.agent_session_tokens == 10000
    assert agent.config.agent_daily_tokens == 50000
