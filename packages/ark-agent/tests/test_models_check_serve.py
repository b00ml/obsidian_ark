"""`POST /v1/models/check`: the save-time connectivity probe over a real `ark serve`.

A candidate config (or the current one, when the body is empty) gets one minimal live
call — short timeout, `max_tokens=1` — and the response is the structured verdict with a
human hint. The response and its log line must never carry a credential: a fake upstream
that echoes the request's Authorization header back in its error message is the witness.
"""

import json

import httpx

from test_confirmation import ENV

CHECK_TOML = """[model]
chat = "openai/fake-chat"
chat_api_base = "{api_base}"
{extra}
[budget.agent]
session_tokens = 100000
daily_tokens = 100000
"""


def start(start_serve, fake_model, *, extra="", env=ENV):
    return start_serve(toml=CHECK_TOML.format(api_base=fake_model.api_base, extra=extra), env=env)


def check(server, body=None):
    with httpx.Client(headers=server.headers, timeout=30) as client:
        response = client.post(f"{server.base}/v1/models/check", json=body or {})
    assert response.status_code == 200
    return response.json()


def test_an_empty_body_probes_the_current_chat_configuration(start_serve, fake_model):
    server = start(start_serve, fake_model)

    result = check(server)

    assert result["ok"] is True
    assert result["category"] == "ok"
    assert result["model"] == "openai/fake-chat"
    assert isinstance(result["latency_ms"], int) and result["latency_ms"] >= 0
    assert result["message"] and result["hint"]
    # the probe is one minimal, non-streaming call (LiteLLM omits `stream` when it is false)
    (request,) = fake_model.requests
    assert request["model"] == "fake-chat"
    assert request["max_tokens"] == 1
    assert request.get("stream") is not True


def test_an_explicit_candidate_model_is_probed_without_being_saved(start_serve, fake_model):
    server = start(start_serve, fake_model)

    result = check(server, {"model": "openai/fake-candidate"})

    assert result["ok"] is True
    assert result["model"] == "openai/fake-candidate"
    assert fake_model.requests[0]["model"] == "fake-candidate"


def test_an_explicit_api_base_rides_with_the_candidate(start_serve, fake_model):
    server = start(start_serve, fake_model)

    check(server, {"model": "openai/fake-candidate", "api_base": fake_model.api_base})
    assert fake_model.requests[0]["model"] == "fake-candidate"


def test_a_tier_probes_what_a_request_with_that_tier_would_use(start_serve, fake_model):
    server = start(start_serve, fake_model, extra='fast = "openai/fake-fast"\n')

    result = check(server, {"tier": "fast"})

    assert result["ok"] is True
    assert result["model"] == "openai/fake-fast"
    assert fake_model.requests[0]["model"] == "fake-fast"


def test_an_auth_failure_is_classified_with_a_hint(start_serve, fake_model):
    fake_model.route("fake-chat", [{"status": 401}])
    server = start(start_serve, fake_model)

    result = check(server)

    assert result["ok"] is False
    assert result["category"] == "auth"
    assert result["hint"]
    assert "Key" in result["hint"] or "key" in result["hint"]


def test_a_missing_model_is_not_found(start_serve, fake_model):
    fake_model.route("fake-chat", [{"status": 404}])
    server = start(start_serve, fake_model)

    result = check(server)

    assert result["ok"] is False
    assert result["category"] == "not_found"


def test_an_unreachable_endpoint_is_network(start_serve, fake_model):
    server = start(start_serve, fake_model)

    result = check(server, {"model": "openai/anything", "api_base": "http://127.0.0.1:9/v1"})

    assert result["ok"] is False
    assert result["category"] == "network"


def test_the_response_never_carries_the_api_key(start_serve, fake_model, monkeypatch):
    marker = "sk-zero-leak-marker-12345"
    monkeypatch.setenv("OPENAI_API_KEY", marker)
    fake_model.route("fake-chat", [{"status": 401, "echo_auth": True}])
    server = start(start_serve, fake_model, env=ENV + f"OPENAI_API_KEY={marker}\n")

    result = check(server)

    assert result["category"] == "auth"
    # the fake echoed the Bearer header into its error message; the response redacted it
    assert marker not in json.dumps(result)
    assert "$OPENAI_API_KEY" in result["message"]


def test_without_a_configured_chat_the_verdict_is_config(start_serve, fake_model):
    toml = "[budget.agent]\nsession_tokens = 100000\n"
    server = start_serve(toml=toml, env=ENV)

    result = check(server)

    assert result["ok"] is False
    assert result["category"] == "config"
    assert result["hint"]
