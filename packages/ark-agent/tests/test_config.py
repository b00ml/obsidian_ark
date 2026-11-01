"""Config changes: [model] chat and chat_api_base, [budget.agent] session_tokens and daily_tokens."""

import tomllib
from pathlib import Path

import pytest


def test_config_has_chat_model_and_agent_budget_fields(tmp_path):
    config_path = tmp_path / "ark.toml"
    config_path.write_text(
        """
vault = "."

[core]
listen = "127.0.0.1:8650"

[model]
chat = "openai/gpt-4"
chat_api_base = "https://api.example.com/v1"

[budget.agent]
session_tokens = 50000
daily_tokens = 500000
""",
        encoding="utf-8",
    )

    # Import load_config from ark_core (it should be extended to support these fields)
    from ark_core.config import load_config

    config = load_config(config_path)

    assert config.chat_model == "openai/gpt-4"
    assert config.chat_api_base == "https://api.example.com/v1"
    assert config.agent_session_tokens == 50000
    assert config.agent_daily_tokens == 500000


def test_config_chat_and_agent_budget_are_optional(tmp_path):
    config_path = tmp_path / "ark.toml"
    config_path.write_text(
        """
vault = "."

[core]
listen = "127.0.0.1:8650"
""",
        encoding="utf-8",
    )

    from ark_core.config import load_config

    config = load_config(config_path)

    assert config.chat_model is None
    assert config.chat_api_base is None
    assert config.agent_session_tokens is None
    assert config.agent_daily_tokens is None


def test_config_rejects_invalid_agent_budget_tokens(tmp_path):
    config_path = tmp_path / "ark.toml"
    config_path.write_text(
        """
vault = "."

[core]
listen = "127.0.0.1:8650"

[budget.agent]
session_tokens = -100
daily_tokens = 1000
""",
        encoding="utf-8",
    )

    from ark_core.config import ConfigError, load_config

    with pytest.raises(ConfigError, match="session_tokens must be a positive whole number"):
        load_config(config_path)
