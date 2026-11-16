"""Integration tests for skill discovery and loading via /v1."""
from pathlib import Path

import pytest

from ark_core.config import load_config
from ark_core.server import create_server


@pytest.fixture
def config_with_skills(tmp_path, fake_model):
    """Config with skills in installation directory."""
    install_dir = tmp_path / "install"
    (install_dir / "skills" / "test-skill").mkdir(parents=True)
    (install_dir / "skills" / "test-skill" / "SKILL.md").write_text("""---
name: test-skill
description: A test skill for integration testing
---

# Test Skill Content

This is the full content.
""")

    # Create config pointing to fake model
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "ark.toml").write_text(
        f"""
vault = "."

[model]
chat = "openai/fake"
chat_api_base = "{fake_model.api_base}"

[budget.agent]
session_tokens = 10000
daily_tokens = 100000
""",
        encoding="utf-8",
    )

    config = load_config(vault / "ark.toml")
    return config, install_dir, vault


def test_system_prompt_includes_skill_index(config_with_skills, tmp_path, monkeypatch):
    """System prompt should contain skill name and description only."""
    config, install_dir, vault = config_with_skills

    # Mock Path.home() to return tmp_path
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    # We can't easily test the full integration without a fake model server,
    # but we can test that Agent receives the skill list
    from ark_agent.agent import Agent

    # Create agent (it should discover skills internally)
    agent = Agent(config, session_id="test", vault=vault, install_dir=install_dir, core_server=create_server(config, recover=False))

    # Verify skills were discovered
    assert len(agent.skills) == 1
    assert agent.skills[0]["name"] == "test-skill"
    assert agent.skills[0]["description"] == "A test skill for integration testing"


def test_ark_load_skill_tool_returns_full_content(config_with_skills, tmp_path, monkeypatch):
    """ark_load_skill tool should return full skill content when called."""
    config, install_dir, vault = config_with_skills

    # Mock Path.home() to return tmp_path
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    from ark_agent.agent import Agent

    # Create agent
    agent = Agent(config, session_id="test", vault=vault, install_dir=install_dir, core_server=create_server(config, recover=False))

    # Simulate calling ark_load_skill
    result = agent._call_local_tool("ark_load_skill", {"name": "test-skill"})

    assert "A test skill for integration testing" in result
    assert "This is the full content." in result


def test_ark_load_skill_unknown_name_returns_error(config_with_skills, tmp_path, monkeypatch):
    """ark_load_skill should return error for unknown skill."""
    config, install_dir, vault = config_with_skills

    # Mock Path.home() to return tmp_path
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    from ark_agent.agent import Agent

    agent = Agent(config, session_id="test", vault=vault, install_dir=install_dir, core_server=create_server(config, recover=False))

    result = agent._call_local_tool("ark_load_skill", {"name": "unknown"})

    assert "error" in result.lower() or "unknown" in result.lower()


def test_agent_adds_skill_system_prompt(config_with_skills, tmp_path, monkeypatch):
    """Agent should add system prompt with skill index to conversation."""
    config, install_dir, vault = config_with_skills

    # Mock Path.home() to return tmp_path
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    from ark_agent.agent import Agent

    agent = Agent(config, session_id="test", vault=vault, install_dir=install_dir, core_server=create_server(config, recover=False))

    # Test _prepare_messages which should inject system prompt
    messages = [{"role": "user", "content": "Hello"}]
    prepared = agent._prepare_messages(messages)

    # Should have system message first
    assert len(prepared) >= 2
    assert prepared[0]["role"] == "system"
    assert "skill" in prepared[0]["content"].lower()
    assert "test-skill" in prepared[0]["content"]
    assert "A test skill for integration testing" in prepared[0]["content"]
