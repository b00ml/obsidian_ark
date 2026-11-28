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


def test_projection_window_and_thresholds_are_configurable(tmp_path):
    """The folding window, the fold threshold and the single-step cap are `[agent]` settings."""
    config_path = tmp_path / "ark.toml"
    config_path.write_text(
        'vault = "."\n\n[agent]\nkeep_recent_steps = 5\nfold_char_threshold = 2400\n'
        'max_tool_result_chars = 6000\n',
        encoding="utf-8",
    )

    from ark_core.config import load_config

    config = load_config(config_path)
    assert config.agent_keep_recent_steps == 5
    assert config.agent_fold_char_threshold == 2400
    assert config.agent_max_tool_result_chars == 6000


def test_projection_window_and_thresholds_are_optional(tmp_path):
    """Unset means the agent's own defaults, as with `standing_budget`."""
    config_path = tmp_path / "ark.toml"
    config_path.write_text('vault = "."\n', encoding="utf-8")

    from ark_core.config import load_config

    config = load_config(config_path)
    assert config.agent_keep_recent_steps is None
    assert config.agent_fold_char_threshold is None
    assert config.agent_max_tool_result_chars is None


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("keep_recent_steps = 0", "keep_recent_steps must be a positive whole number"),
        ("fold_char_threshold = -1", "fold_char_threshold must be a positive whole number"),
        ("max_tool_result_chars = 0", "max_tool_result_chars must be a positive whole number"),
    ],
)
def test_config_rejects_a_nonpositive_projection_setting(tmp_path, line, message):
    """A zero-length step cap or a zero-step window cannot describe a usable projection."""
    config_path = tmp_path / "ark.toml"
    config_path.write_text(f'vault = "."\n\n[agent]\n{line}\n', encoding="utf-8")

    from ark_core.config import ConfigError, load_config

    with pytest.raises(ConfigError, match=message):
        load_config(config_path)


def test_trace_retention_is_a_core_setting(tmp_path):
    """`core.trace_keep_last` bounds the trace directory; 500 is the documented default."""
    config_path = tmp_path / "ark.toml"
    config_path.write_text('vault = "."\n\n[core]\ntrace_keep_last = 50\n', encoding="utf-8")

    from ark_core.config import load_config

    assert load_config(config_path).core_trace_keep_last == 50

    config_path.write_text('vault = "."\n', encoding="utf-8")
    assert load_config(config_path).core_trace_keep_last == 500


def test_config_rejects_a_nonpositive_trace_retention(tmp_path):
    config_path = tmp_path / "ark.toml"
    config_path.write_text('vault = "."\n\n[core]\ntrace_keep_last = 0\n', encoding="utf-8")

    from ark_core.config import ConfigError, load_config

    with pytest.raises(ConfigError, match="trace_keep_last must be a positive whole number"):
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



def test_model_tier_keys_are_configurable_and_optional(tmp_path):
    """`[model] fast / deep` and their api bases, plus `context_window` and `deep_reasoning_effort`.

    Every key is optional: an `ark.toml` that only names `chat` loads exactly as before.
    """
    config_path = tmp_path / "ark.toml"
    config_path.write_text(
        'vault = "."\n\n[model]\n'
        'chat = "openai/fake-chat"\n'
        'fast = "openai/fake-fast"\n'
        'fast_api_base = "https://fast.example.com/v1"\n'
        'deep = "openai/fake-deep"\n'
        'deep_api_base = "https://deep.example.com/v1"\n'
        "context_window = 65536\n"
        'deep_reasoning_effort = "high"\n',
        encoding="utf-8",
    )

    from ark_core.config import load_config

    config = load_config(config_path)
    assert config.fast_model == "openai/fake-fast"
    assert config.fast_api_base == "https://fast.example.com/v1"
    assert config.deep_model == "openai/fake-deep"
    assert config.deep_api_base == "https://deep.example.com/v1"
    assert config.model_context_window == 65536
    assert config.deep_reasoning_effort == "high"

    config_path.write_text('vault = "."\n\n[model]\nchat = "openai/fake-chat"\n', encoding="utf-8")
    config = load_config(config_path)
    assert config.fast_model is None
    assert config.fast_api_base is None
    assert config.deep_model is None
    assert config.deep_api_base is None
    assert config.model_context_window is None
    assert config.deep_reasoning_effort is None
    assert config.model_fallbacks == ()


def test_model_fallbacks_accept_names_and_objects(tmp_path):
    """A fallback is a bare model name or `{model, api_base?}`; both shapes may mix."""
    config_path = tmp_path / "ark.toml"
    config_path.write_text(
        'vault = "."\n\n[model]\n'
        'fallbacks = ["openai/backup-a", {model = "openai/backup-b", api_base = "https://b.example.com/v1"}]\n',
        encoding="utf-8",
    )

    from ark_core.config import load_config

    fallbacks = load_config(config_path).model_fallbacks
    assert [(f.model, f.api_base) for f in fallbacks] == [
        ("openai/backup-a", None),
        ("openai/backup-b", "https://b.example.com/v1"),
    ]


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ('fast = 42', "[model] fast must be a string"),
        ('deep = ["x"]', "[model] deep must be a string"),
        ('fast_api_base = 1', "[model] fast_api_base must be a string"),
        ('deep_api_base = true', "[model] deep_api_base must be a string"),
        ('deep_reasoning_effort = 3', "[model] deep_reasoning_effort must be a string"),
        ("context_window = 0", "[model] context_window must be a positive whole number"),
        ("context_window = true", "[model] context_window must be a positive whole number"),
        ("fallbacks = \"backup\"", "[model] fallbacks must be a list"),
        ('fallbacks = [42]', "[model] fallbacks entry must be a model name or a"),
        ('fallbacks = [{api_base = "https://x"}]', "[model] fallbacks entry must be a model name or a"),
        ('fallbacks = [{model = "m", api_base = 2}]', "[model] fallbacks entry's api_base must be a string"),
    ],
)
def test_config_rejects_an_unusable_model_tier_key(tmp_path, line, message):
    """A bad tier key is refused at load time with the key named, not at first use."""
    config_path = tmp_path / "ark.toml"
    config_path.write_text(f'vault = "."\n\n[model]\n{line}\n', encoding="utf-8")

    from ark_core.config import ConfigError, load_config

    with pytest.raises(ConfigError, match=message.replace("[model]", r"\[model\]")):
        load_config(config_path)


def test_compact_threshold_ratio_is_configurable_with_the_agent_default(tmp_path):
    """`[agent] compact_threshold_ratio`: unset means 0.75; 0.95 is the closed ceiling."""
    config_path = tmp_path / "ark.toml"
    config_path.write_text('vault = "."\n\n[agent]\ncompact_threshold_ratio = 0.6\n', encoding="utf-8")

    from ark_core.config import load_config

    assert load_config(config_path).agent_compact_threshold_ratio == 0.6

    config_path.write_text('vault = "."\n\n[agent]\ncompact_threshold_ratio = 0.95\n', encoding="utf-8")
    assert load_config(config_path).agent_compact_threshold_ratio == 0.95

    config_path.write_text('vault = "."\n', encoding="utf-8")
    assert load_config(config_path).agent_compact_threshold_ratio is None


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("compact_threshold_ratio = 0.3", "compact_threshold_ratio must be in (0.3, 0.95]"),
        ("compact_threshold_ratio = 0.96", "compact_threshold_ratio must be in (0.3, 0.95]"),
        ("compact_threshold_ratio = 1.5", "compact_threshold_ratio must be in (0.3, 0.95]"),
        ('compact_threshold_ratio = "0.75"', "compact_threshold_ratio must be in (0.3, 0.95]"),
        ("compact_threshold_ratio = true", "compact_threshold_ratio must be in (0.3, 0.95]"),
    ],
)
def test_config_rejects_an_unusable_compact_threshold_ratio(tmp_path, line, message):
    config_path = tmp_path / "ark.toml"
    config_path.write_text(f'vault = "."\n\n[agent]\n{line}\n', encoding="utf-8")

    from ark_core.config import ConfigError, load_config

    with pytest.raises(ConfigError, match=message.replace("(", r"\(").replace(")", r"\)")):
        load_config(config_path)
