"""Tests for agent budget checks."""

from datetime import date

import pytest

from ark_agent.agent import Agent
from ark_core.config import load_config


@pytest.mark.anyio
async def test_agent_yields_budget_exceeded_when_session_limit_reached(tmp_path, fake_model):
    """Agent yields ark.error (budget) when session budget exceeded."""
    vault = tmp_path / "vault"
    vault.mkdir()

    (vault / "ark.toml").write_text(
        f"""
vault = "."

[model]
chat = "openai/fake"
chat_api_base = "{fake_model.api_base}"

[budget.agent]
session_tokens = 5000
daily_tokens = 10000
"""
    )

    # Set up usage file with session already at limit
    (vault / ".ark").mkdir()
    usage_file = vault / ".ark" / "agent-usage.json"
    usage_file.write_text(
        '{"sessions": {"sess-123": {"tokens": 5000}}, "daily": {"tokens": 1000, "date": "2024-01-01"}}'
    )

    config = load_config(vault / "ark.toml")
    agent = Agent(config, "sess-123", vault)
    messages = [{"role": "user", "content": "Hello"}]

    events = []
    async for event in agent.run_turn(messages):
        events.append(event)

    # Should yield budget error immediately
    assert len(events) >= 1
    error_event = next((e for e in events if e.get("event") == "ark.error"), None)
    assert error_event is not None
    data = error_event["data"]
    assert data["code"] == "budget"
    assert "session" in data["message"].lower()


@pytest.mark.anyio
async def test_agent_yields_budget_exceeded_when_daily_limit_reached(tmp_path, fake_model):
    """Agent yields ark.error (budget) when daily budget exceeded."""
    vault = tmp_path / "vault"
    vault.mkdir()

    (vault / "ark.toml").write_text(
        f"""
vault = "."

[model]
chat = "openai/fake"
chat_api_base = "{fake_model.api_base}"

[budget.agent]
session_tokens = 50000
daily_tokens = 10000
"""
    )

    today = str(date.today())

    # Set up usage file with daily already at limit
    (vault / ".ark").mkdir()
    usage_file = vault / ".ark" / "agent-usage.json"
    usage_file.write_text(f'{{"sessions": {{}}, "daily": {{"tokens": 10000, "date": "{today}"}}}}')

    config = load_config(vault / "ark.toml")
    agent = Agent(config, "sess-new", vault)
    messages = [{"role": "user", "content": "Hello"}]

    events = []
    async for event in agent.run_turn(messages):
        events.append(event)

    # Should yield budget error immediately
    error_event = next((e for e in events if e.get("event") == "ark.error"), None)
    assert error_event is not None
    data = error_event["data"]
    assert data["code"] == "budget"
    assert "daily" in data["message"].lower()


@pytest.mark.anyio
async def test_agent_proceeds_when_budget_available(tmp_path, fake_model):
    """Agent proceeds normally when budget is available."""
    vault = tmp_path / "vault"
    vault.mkdir()

    (vault / "ark.toml").write_text(
        f"""
vault = "."

[model]
chat = "openai/fake"
chat_api_base = "{fake_model.api_base}"

[budget.agent]
session_tokens = 50000
daily_tokens = 100000
"""
    )

    # Set up fake model to return simple response
    fake_model.script = [{"content": "Hello back!"}]

    config = load_config(vault / "ark.toml")
    agent = Agent(config, "sess-new", vault)
    messages = [{"role": "user", "content": "Hello"}]

    events = []
    async for event in agent.run_turn(messages):
        events.append(event)

    # Should NOT yield budget error
    error_events = [e for e in events if e.get("event") == "ark.error"]
    budget_errors = [e for e in error_events if e["data"].get("code") == "budget"]
    assert len(budget_errors) == 0

    # Should yield streaming chunks
    chunk_events = [e for e in events if e.get("type") == "chat.completion.chunk"]
    assert len(chunk_events) > 0
