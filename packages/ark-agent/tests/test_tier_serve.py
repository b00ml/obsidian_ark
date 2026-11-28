"""Tier routing over a real `ark serve`: which model serves, what falls back, what the trace says.

The FakeModel routes one script per model name, so `chat` / `fast` / `deep` are three names on
one endpoint and the answer text names the model that actually served. The trajectory
(`.ark/traces/`) is the contract for "requested tier, actual model, did it fall back" — the
tiers a client may choose come from `/v1/models`.
"""

import json

import httpx

from test_confirmation import ENV, events

CHAT, FAST, DEEP = "STANDARD-ANSWER", "FAST-ANSWER", "DEEP-ANSWER"

TIER_TOML = """[model]
chat = "openai/fake-chat"
chat_api_base = "{api_base}"
{tiers}{effort}[budget.agent]
session_tokens = 100000
daily_tokens = 100000
"""

FULL_TIERS = 'fast = "openai/fake-fast"\ndeep = "openai/fake-deep"\n'


def start(start_serve, fake_model, *, tiers=True, effort=""):
    fake_model.route("fake-chat", [{"content": CHAT}])
    if tiers:
        fake_model.route("fake-fast", [{"content": FAST}])
        fake_model.route("fake-deep", [{"content": DEEP}])
    return start_serve(
        toml=TIER_TOML.format(api_base=fake_model.api_base, tiers=FULL_TIERS if tiers else "", effort=effort),
        env=ENV,
    )


def answer(server, tier=None):
    """One chat turn's streamed answer text; `ark.tier` sent when the test names one."""
    ark = {"tier": tier} if tier else {}
    body = {"model": "ark", "stream": True, "messages": [{"role": "user", "content": "hi"}], "ark": ark}
    deltas = []
    with httpx.Client(headers=server.headers, timeout=60) as client:
        with client.stream("POST", f"{server.base}/v1/chat/completions", json=body) as response:
            assert response.status_code == 200
            for event, data in events(response):
                if event == "chunk" and data.get("choices"):
                    delta = data["choices"][0]["delta"].get("content")
                    if delta:
                        deltas.append(delta)
    return "".join(deltas)


def trace(server) -> dict:
    (path,) = sorted((server.vault / ".ark" / "traces").rglob("*.json"))
    return json.loads(path.read_text(encoding="utf-8"))


def test_auto_serves_the_conversation_model_with_nothing_in_front(start_serve, fake_model):
    server = start(start_serve, fake_model)

    assert answer(server, tier="auto") == CHAT

    assert fake_model.requests[0]["model"] == "fake-chat"
    model = trace(server)["model"]
    assert model["name"] == "openai/fake-chat"
    assert model["requested_tier"] == "auto"
    assert model["fallback"] is False


def test_a_chat_request_without_a_tier_behaves_exactly_as_before(start_serve, fake_model):
    """No `ark.tier` in the request: the old default path, and the trace still names it `auto`."""
    server = start(start_serve, fake_model)

    assert answer(server) == CHAT

    assert fake_model.requests[0]["model"] == "fake-chat"
    model = trace(server)["model"]
    assert model["requested_tier"] == "auto" and model["fallback"] is False


def test_fast_tier_serves_the_fast_model(start_serve, fake_model):
    server = start(start_serve, fake_model)

    assert answer(server, tier="fast") == FAST

    assert fake_model.requests[0]["model"] == "fake-fast"
    model = trace(server)["model"]
    assert model["name"] == "openai/fake-fast"
    assert model["requested_tier"] == "fast" and model["fallback"] is False


def test_deep_tier_serves_the_deep_model_and_passes_the_reasoning_effort(start_serve, fake_model):
    server = start(start_serve, fake_model, effort='deep_reasoning_effort = "high"\n')

    assert answer(server, tier="deep") == DEEP

    assert fake_model.requests[0]["model"] == "fake-deep"
    assert fake_model.requests[0]["reasoning_effort"] == "high"
    assert trace(server)["model"]["requested_tier"] == "deep"


def test_a_configured_deep_tier_without_an_effort_sends_none(start_serve, fake_model):
    server = start(start_serve, fake_model)

    assert answer(server, tier="deep") == DEEP

    assert "reasoning_effort" not in fake_model.requests[0]


def test_an_unconfigured_tier_falls_back_to_chat_and_the_trace_says_so(start_serve, fake_model):
    server = start(start_serve, fake_model, tiers=False)

    assert answer(server, tier="fast") == CHAT

    assert fake_model.requests[0]["model"] == "fake-chat"
    model = trace(server)["model"]
    assert model["name"] == "openai/fake-chat"
    assert model["requested_tier"] == "fast"
    assert model["fallback"] is True


def test_models_names_the_tiers_a_client_may_pick(start_serve, fake_model):
    server = start(start_serve, fake_model)

    with httpx.Client(headers=server.headers, timeout=30) as client:
        served = client.get(f"{server.base}/v1/models").json()["tiers"]

    assert served == ["auto", "chat", "fast", "deep"]
