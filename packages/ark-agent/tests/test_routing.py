"""`tier` routing: the deterministic map from a request's tier to the model that serves it.

ADR 0003 keeps the loop flat: `auto` is answered by the conversation model
with no classifier call in front, and an unconfigured `fast` / `deep` tier
falls back to `chat` instead of erroring. The resolver is pure so the serve
tests only have to prove the wiring, not the table.
"""

import pytest

from ark_agent.routing import resolve_tier
from ark_core.config import load_config


@pytest.fixture
def make_config(tmp_path):
    def _make(model_lines: str):
        config_path = tmp_path / "ark.toml"
        config_path.write_text(f'vault = "."\n\n[model]\n{model_lines}\n', encoding="utf-8")
        return load_config(config_path)

    return _make


def test_auto_and_chat_resolve_to_the_conversation_model(make_config):
    config = make_config('chat = "openai/fake-chat"\nchat_api_base = "https://chat.example.com/v1"')
    for tier in ("auto", "chat"):
        route = resolve_tier(tier, config)
        assert route.model == "openai/fake-chat"
        assert route.api_base == "https://chat.example.com/v1"
        assert route.tier == "chat"
        assert route.requested_tier == tier
        assert route.fallback is False
        assert route.reasoning_effort is None


def test_fast_resolves_to_the_fast_model_when_configured(make_config):
    config = make_config(
        'chat = "openai/fake-chat"\nfast = "openai/fake-fast"\nfast_api_base = "https://fast.example.com/v1"'
    )
    route = resolve_tier("fast", config)
    assert route.model == "openai/fake-fast"
    assert route.api_base == "https://fast.example.com/v1"
    assert route.tier == "fast"
    assert route.fallback is False


def test_a_tier_without_its_own_api_base_is_served_from_the_chat_endpoint(make_config):
    config = make_config('chat = "openai/fake-chat"\nchat_api_base = "https://chat.example.com/v1"\nfast = "openai/fake-fast"')
    route = resolve_tier("fast", config)
    assert route.model == "openai/fake-fast"
    assert route.api_base == "https://chat.example.com/v1"


def test_deep_resolves_to_the_deep_model_and_passes_the_reasoning_effort(make_config):
    config = make_config('chat = "openai/fake-chat"\ndeep = "openai/fake-deep"\ndeep_reasoning_effort = "high"')
    route = resolve_tier("deep", config)
    assert route.model == "openai/fake-deep"
    assert route.tier == "deep"
    assert route.reasoning_effort == "high"


def test_deep_without_an_effort_passes_none(make_config):
    config = make_config('chat = "openai/fake-chat"\ndeep = "openai/fake-deep"')
    assert resolve_tier("deep", config).reasoning_effort is None


def test_an_unconfigured_fast_tier_falls_back_to_chat_and_says_so(make_config):
    config = make_config('chat = "openai/fake-chat"')
    route = resolve_tier("fast", config)
    assert route.model == "openai/fake-chat"
    assert route.tier == "chat"
    assert route.requested_tier == "fast"
    assert route.fallback is True


def test_an_unconfigured_deep_tier_falls_back_to_chat_without_the_effort(make_config):
    """The effort belongs to the deep model; a chat fallback must not carry it."""
    config = make_config('chat = "openai/fake-chat"\ndeep_reasoning_effort = "high"')
    route = resolve_tier("deep", config)
    assert route.fallback is True
    assert route.reasoning_effort is None


def test_an_unknown_tier_is_refused(make_config):
    config = make_config('chat = "openai/fake-chat"')
    with pytest.raises(ValueError, match="tier"):
        resolve_tier("turbo", config)
