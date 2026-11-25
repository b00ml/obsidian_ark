"""Config changes: [model] chat and chat_api_base, [budget.agent] session_tokens and daily_tokens."""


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


def test_standing_budget_is_configurable_and_optional(tmp_path):
    """The standing layer's budget is `[agent] standing_budget`; unset means the agent default."""
    config_path = tmp_path / "ark.toml"
    config_path.write_text('vault = "."\n\n[agent]\nstanding_budget = 3000\n', encoding="utf-8")

    from ark_core.config import load_config

    assert load_config(config_path).agent_standing_budget == 3000

    config_path.write_text('vault = "."\n', encoding="utf-8")
    assert load_config(config_path).agent_standing_budget is None


def test_config_rejects_a_nonpositive_standing_budget(tmp_path):
    config_path = tmp_path / "ark.toml"
    config_path.write_text('vault = "."\n\n[agent]\nstanding_budget = 0\n', encoding="utf-8")

    from ark_core.config import ConfigError, load_config

    with pytest.raises(ConfigError, match="standing_budget must be a positive whole number"):
        load_config(config_path)


def test_tool_disclosure_threshold_is_configurable_and_optional(tmp_path):
    """`[agent] tool_disclosure_threshold`: unset means the agent's own default."""
    config_path = tmp_path / "ark.toml"
    config_path.write_text(
        'vault = "."\n\n[agent]\ntool_disclosure_threshold = 12\n', encoding="utf-8")

    from ark_core.config import load_config

    assert load_config(config_path).agent_tool_disclosure_threshold == 12

    config_path.write_text('vault = "."\n', encoding="utf-8")
    assert load_config(config_path).agent_tool_disclosure_threshold is None


@pytest.mark.parametrize("value", [0, -3, "many", True])
def test_config_rejects_an_unusable_tool_disclosure_threshold(tmp_path, value):
    config_path = tmp_path / "ark.toml"
    literal = f'"{value}"' if isinstance(value, str) else str(value).lower() if isinstance(value, bool) else str(value)
    config_path.write_text(
        f'vault = "."\n\n[agent]\ntool_disclosure_threshold = {literal}\n', encoding="utf-8")

    from ark_core.config import ConfigError, load_config

    with pytest.raises(ConfigError, match="tool_disclosure_threshold must be a positive whole number"):
        load_config(config_path)


def test_tool_timeout_is_configurable_and_optional(tmp_path):
    """One tool call's time budget is `[agent] tool_timeout_seconds`, in seconds."""
    config_path = tmp_path / "ark.toml"
    config_path.write_text('vault = "."\n\n[agent]\ntool_timeout_seconds = 15.5\n', encoding="utf-8")

    from ark_core.config import load_config

    assert load_config(config_path).agent_tool_timeout_seconds == 15.5

    config_path.write_text('vault = "."\n', encoding="utf-8")
    assert load_config(config_path).agent_tool_timeout_seconds is None


@pytest.mark.parametrize("value", ["0", "-1", "true"])
def test_config_rejects_an_unusable_tool_timeout(tmp_path, value):
    config_path = tmp_path / "ark.toml"
    config_path.write_text(f'vault = "."\n\n[agent]\ntool_timeout_seconds = {value}\n', encoding="utf-8")

    from ark_core.config import ConfigError, load_config

    with pytest.raises(ConfigError, match="tool_timeout_seconds must be a positive number"):
        load_config(config_path)

