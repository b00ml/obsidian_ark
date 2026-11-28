"""`probe_model`: one minimal live call, classified into a stable category.

The probe is the shared logic behind `POST /v1/models/check` and `ark doctor --probe`.
Its seam is `probe_model` with an injected `caller`: the tests never touch the network,
they script what a model endpoint (or LiteLLM in front of it) would raise, and assert
the category, the human hint and the credential redaction that the response carries.
"""

import asyncio

import pytest

from ark_core.probe import HINTS, PROBE_CATEGORIES, ProbeResult, classify_exception, probe_model


def with_cause(exc, cause=None):
    """Attach the cause chain a real call stack would have produced."""
    if cause is not None:
        exc.__cause__ = cause
    return exc


def litellm_exc(name, message, status=None):
    """One of LiteLLM's own exception classes, built the way LiteLLM builds it."""
    import litellm

    cls = getattr(litellm.exceptions, name)
    if name == "APIError":  # its signature starts with the status code
        exc = cls(status if status is not None else 500, message, "openai", "fake")
    else:
        exc = cls(message, model="fake", llm_provider="openai")
    if status is not None and name != "APIError":
        exc.status_code = status
    return exc


def run_probe(caller, model="openai/fake", api_base=None):
    return asyncio.run(probe_model(model, api_base, caller=caller))


class ScriptedCaller:
    """The injectable stand-in for the real LiteLLM call: records, then raises or answers."""

    def __init__(self, outcome=None):
        self.outcome = outcome
        self.calls: list[dict] = []

    async def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome or "ok"


# ------------------------------------------------------------------- classify

def test_rate_limit_error_maps_to_rate_limit():
    assert classify_exception(litellm_exc("RateLimitError", "quota")) == "rate_limit"


def test_a_429_status_codes_as_rate_limit_even_in_a_generic_error():
    assert classify_exception(litellm_exc("APIError", "busy", status=429)) == "rate_limit"


def test_authentication_and_permission_errors_map_to_auth():
    assert classify_exception(litellm_exc("AuthenticationError", "bad key")) == "auth"
    assert classify_exception(litellm_exc("APIError", "forbidden", status=403)) == "auth"


def test_missing_credentials_message_codes_as_auth():
    exc = litellm_exc("InternalServerError", "OpenAIException - Missing credentials in environment")
    assert classify_exception(exc) == "auth"


def test_not_found_error_maps_to_not_found():
    assert classify_exception(litellm_exc("NotFoundError", "no such model", status=404)) == "not_found"


def test_bad_request_and_context_window_map_to_config():
    assert classify_exception(litellm_exc("BadRequestError", "bad messages", status=400)) == "config"
    assert classify_exception(litellm_exc("ContextWindowExceededError", "too long")) == "config"


def test_connection_errors_map_to_network():
    import httpx
    import openai

    cause = openai.APIConnectionError(request=httpx.Request("POST", "http://endpoint/v1/chat/completions"))
    wrapped = with_cause(litellm_exc("InternalServerError", "OpenAIException - Connection error."), cause)
    assert classify_exception(wrapped) == "network"


def test_timeout_errors_map_to_timeout():
    assert classify_exception(litellm_exc("Timeout", "Request timed out")) == "timeout"


def test_server_errors_map_to_upstream():
    assert classify_exception(litellm_exc("ServiceUnavailableError", "down", status=503)) == "upstream"
    assert classify_exception(litellm_exc("InternalServerError", "boom", status=500)) == "upstream"


def test_mid_stream_breaks_map_to_network():
    assert classify_exception(litellm_exc("MidStreamFallbackError", "stream broke")) == "network"


def test_every_category_has_a_hint():
    assert set(PROBE_CATEGORIES) == set(HINTS)
    for _category, hint in HINTS.items():
        assert isinstance(hint, str) and hint


# ---------------------------------------------------------------- probe_model


def test_a_successful_call_reports_ok_with_latency():
    caller = ScriptedCaller("ok")
    result = run_probe(caller, api_base="http://127.0.0.1:9/v1")

    assert isinstance(result, ProbeResult)
    assert result.ok is True
    assert result.category == "ok"
    assert result.model == "openai/fake"
    assert result.latency_ms >= 0
    assert result.hint


def test_the_probe_call_is_minimal_and_single():
    caller = ScriptedCaller()
    run_probe(caller, api_base="http://endpoint/v1")

    (call,) = caller.calls
    assert call["model"] == "openai/fake"
    assert call["api_base"] == "http://endpoint/v1"
    assert call["max_tokens"] == 1
    assert call["stream"] is False
    assert call["num_retries"] == 0
    assert call["timeout"] == pytest.approx(10.0)


def test_an_auth_failure_carries_the_category_and_hint():
    caller = ScriptedCaller(litellm_exc("AuthenticationError", "invalid key"))
    result = run_probe(caller)

    assert result.ok is False
    assert result.category == "auth"
    assert result.model == "openai/fake"
    assert result.hint == HINTS["auth"]


def test_an_unreachable_endpoint_is_network_with_a_hint():
    import httpx
    import openai

    cause = openai.APIConnectionError(request=httpx.Request("POST", "http://endpoint/v1/chat/completions"))
    caller = ScriptedCaller(with_cause(litellm_exc("InternalServerError", "Connection error."), cause))
    result = run_probe(caller)

    assert result.ok is False
    assert result.category == "network"


def test_a_timeout_is_its_own_category():
    caller = ScriptedCaller(litellm_exc("Timeout", "timed out"))
    result = run_probe(caller)

    assert result.ok is False
    assert result.category == "timeout"


def test_error_messages_are_redacted_of_environment_credentials(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-zero-leak-marker-123")
    caller = ScriptedCaller(litellm_exc("AuthenticationError", "key sk-zero-leak-marker-123 was rejected"))
    result = run_probe(caller)

    assert "sk-zero-leak-marker-123" not in result.message
    assert "$OPENAI_API_KEY" in result.message
