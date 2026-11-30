"""`POST /v1/creation/inline` over a real `ark serve`: the 微伴写 fast-track rewrite.

Seam 2 of the Spec 3b testing decisions. Everything here is observed from the outside: an
HTTP response, the request the service actually sent to the model endpoint (`FakeModel`
records it), the vault's usage files and the vault's session list. Nothing imports a route
body, and nothing asserts on an internal prompt builder — the prompt is checked through
the wire the model receives.

The contract these responses must satisfy lives in `ark_agent.contracts` and is pinned by
`test_contract.py`'s snapshot byte-equality gate; this file proves the behaviour.
"""

import json
from datetime import date

import httpx

from test_confirmation import ENV

TEXT = "原文是这么写的：我们需要把这个功能做得更好一点，让它能够覆盖更多的使用场景。"

CONCISE, POLISH, EXPAND = "更精简的改写", "更自然的改写", "更详细的改写"


def toml(api_base: str, *, budget: str = "", fast: bool = True) -> str:
    """`[model] chat` plus the optional fast tier and `[budget.agent]` block."""
    tiers = 'fast = "openai/fake-fast"\n' if fast else ""
    return (
        '[model]\nchat = "openai/fake-chat"\n'
        f'chat_api_base = "{api_base}"\n{tiers}\n{budget}'
    )


def serve(start_serve, fake_model, *, budget: str = "", fast: bool = True):
    """A real `ark serve` whose chat/fast tiers both answer through `FakeModel`."""
    fake_model.route("fake-chat", [{"content": "对话档回答"}])
    fake_model.route("fake-fast", [{"content": "快速档回答"}])
    return start_serve(toml=toml(fake_model.api_base, budget=budget, fast=fast), env=ENV)


def post_inline(server, body: dict, timeout: float = 60):
    with httpx.Client(headers=server.headers, timeout=timeout) as client:
        return client.post(f"{server.base}/v1/creation/inline", json=body)


def rewrite(server, action: str = "concise", **extra) -> dict:
    """One successful rewrite's response body."""
    response = post_inline(server, {"text": TEXT, "action": action, **extra})
    assert response.status_code == 200, response.text
    return response.json()


def daily_tokens(server) -> int:
    """The vault's persisted daily agent spend (`<vault>/.ark/agent-daily-usage.json`)."""
    path = server.vault / ".ark" / "agent-daily-usage.json"
    if not path.exists():
        return 0
    return json.loads(path.read_text(encoding="utf-8"))["tokens"]


def sessions(server) -> list[dict]:
    with httpx.Client(headers=server.headers, timeout=30) as client:
        return client.get(f"{server.base}/v1/sessions").json()["data"]


def chat_turn(server, session_id: str = "sess-1") -> None:
    """One ordinary conversation turn, so a live session exists before the inline call."""
    body = {
        "model": "ark",
        "stream": True,
        "messages": [{"role": "user", "content": "你好"}],
        "ark": {"session_id": session_id},
    }
    with httpx.Client(headers=server.headers, timeout=60) as client:
        with client.stream("POST", f"{server.base}/v1/chat/completions", json=body) as response:
            assert response.status_code == 200
            for _ in response.iter_lines():
                pass


# ------------------------------------------------------------------ the happy path


def test_a_rewrite_returns_the_new_text_the_model_that_served_it_and_its_usage(start_serve, fake_model):
    server = serve(start_serve, fake_model)
    # FakeModel's non-streaming branch reports `tokens` split evenly across the two halves.
    fake_model.tokens = 52
    fake_model.route("fake-fast", [{"content": CONCISE}])

    body = rewrite(server, "concise")

    assert body["rewritten"].strip() == CONCISE
    assert body["model"] == "openai/fake-fast"
    assert body.get("fallback_from") in (None, "")
    assert body["usage"] == {"prompt": 26, "completion": 26, "total": 52}


def test_each_preset_action_and_a_custom_instruction_reach_the_model_as_its_own_ask(start_serve, fake_model):
    server = serve(start_serve, fake_model)
    fake_model.route(
        "fake-fast",
        [{"content": CONCISE}, {"content": POLISH}, {"content": EXPAND}, {"content": "自定义改写"}],
    )

    rewrite(server, "concise")
    rewrite(server, "polish")
    rewrite(server, "expand")
    rewrite(server, "custom", instruction="改写成更短的清单体")

    asks = [json.dumps(request["messages"], ensure_ascii=False) for request in fake_model.requests]
    assert len(asks) == 4
    # Every ask carries the selected passage verbatim, so the model rewrites what was selected.
    assert all(TEXT in ask for ask in asks)
    # Each action is its own instruction: the four asks are four different prompts.
    assert len(set(asks)) == 4
    assert "改写成更短的清单体" in asks[3]


def test_context_before_and_after_are_sent_as_reference_but_the_passage_to_rewrite_is_the_text(
    start_serve, fake_model
):
    server = serve(start_serve, fake_model)
    fake_model.route("fake-fast", [{"content": CONCISE}])

    rewrite(server, "polish", context_before="上一段讲的是背景。", context_after="下一段讲的是结论。")

    sent = json.dumps(fake_model.requests[0]["messages"], ensure_ascii=False)
    assert "上一段讲的是背景。" in sent and "下一段讲的是结论。" in sent
    assert TEXT in sent


# ------------------------------------------------------------------ refusal before any model call


def test_custom_action_without_an_instruction_is_refused_before_any_model_request(start_serve, fake_model):
    server = serve(start_serve, fake_model)

    response = post_inline(server, {"text": TEXT, "action": "custom"})

    assert response.status_code == 422
    assert "instruction" in response.text
    assert fake_model.requests == []


def test_custom_action_with_a_blank_instruction_is_refused_the_same_way(start_serve, fake_model):
    server = serve(start_serve, fake_model)

    response = post_inline(server, {"text": TEXT, "action": "custom", "instruction": "   "})

    assert response.status_code == 422
    assert fake_model.requests == []


def test_empty_text_is_refused_before_any_model_request(start_serve, fake_model):
    server = serve(start_serve, fake_model)

    response = post_inline(server, {"text": "  ", "action": "polish"})

    assert response.status_code == 422
    assert fake_model.requests == []


def test_an_unknown_action_is_refused_before_any_model_request(start_serve, fake_model):
    server = serve(start_serve, fake_model)

    response = post_inline(server, {"text": TEXT, "action": "summarise"})

    assert response.status_code == 422
    assert fake_model.requests == []


# ------------------------------------------------------------------ tier resolution


def test_without_a_fast_model_the_chat_model_serves_and_the_response_names_the_fallback(start_serve, fake_model):
    server = serve(start_serve, fake_model, fast=False)

    body = rewrite(server, "polish")

    assert fake_model.requests[0]["model"] == "fake-chat"
    assert body["rewritten"].strip() == "对话档回答"
    assert body["model"] == "openai/fake-chat"
    assert body["fallback_from"] == "fast"


def test_a_configured_fast_model_serves_the_request(start_serve, fake_model):
    server = serve(start_serve, fake_model)

    body = rewrite(server, "expand")

    assert fake_model.requests[0]["model"] == "fake-fast"
    assert body["model"] == "openai/fake-fast"
    assert body.get("fallback_from") in (None, "")


# ------------------------------------------------------------------ thinking blocks


def test_a_thinking_reply_returns_only_the_business_text(start_serve, fake_model):
    server = serve(start_serve, fake_model)
    fake_model.route(
        "fake-fast",
        [{"think": "先分析这段文字的语气，再决定怎么改。", "content": CONCISE}],
    )

    body = rewrite(server, "polish")

    assert body["rewritten"].strip() == CONCISE
    assert "先分析这段文字的语气" not in body["rewritten"]


def test_an_empty_rewrite_is_an_error_rather_than_an_empty_replacement(start_serve, fake_model):
    server = serve(start_serve, fake_model)
    fake_model.route("fake-fast", [{"content": "   "}])

    response = post_inline(server, {"text": TEXT, "action": "concise"})

    assert response.status_code == 502
    assert "改写" in response.text


# ------------------------------------------------------------------ budget


def test_without_a_configured_budget_the_rewrite_succeeds_and_the_spend_is_recorded(start_serve, fake_model):
    server = serve(start_serve, fake_model)
    fake_model.tokens = 40
    fake_model.route("fake-fast", [{"content": CONCISE}])

    rewrite(server, "concise")

    assert daily_tokens(server) == 40


def test_an_exhausted_session_budget_refuses_before_the_model_call_and_spends_nothing(start_serve, fake_model):
    server = serve(
        start_serve,
        fake_model,
        budget="[budget.agent]\nsession_tokens = 100\ndaily_tokens = 1000000\n",
    )
    fake_model.route(
        "fake-fast",
        [
            {"content": CONCISE, "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}},
            {"content": "第二次不该被问到"},
        ],
    )

    assert rewrite(server, "concise")["rewritten"].strip() == CONCISE  # spends 150 > the 100 cap
    spent_after_first = daily_tokens(server)
    requests_after_first = len(fake_model.requests)

    response = post_inline(server, {"text": TEXT, "action": "polish"})

    assert response.status_code == 429
    assert "session" in response.text.lower()
    assert len(fake_model.requests) == requests_after_first
    assert daily_tokens(server) == spent_after_first


def test_an_exhausted_daily_budget_refuses_before_the_model_call_and_spends_nothing(start_serve, fake_model):
    server = serve(
        start_serve,
        fake_model,
        budget="[budget.agent]\nsession_tokens = 1000000\ndaily_tokens = 10\n",
    )
    usage_file = server.vault / ".ark" / "agent-daily-usage.json"
    usage_file.write_text(json.dumps({"tokens": 25, "date": str(date.today())}), encoding="utf-8")

    response = post_inline(server, {"text": TEXT, "action": "concise"})

    assert response.status_code == 429
    assert "daily" in response.text.lower()
    assert fake_model.requests == []
    assert json.loads(usage_file.read_text(encoding="utf-8"))["tokens"] == 25


# ------------------------------------------------------------------ zero session footprint


def test_a_rewrite_creates_no_session_and_no_turn(start_serve, fake_model):
    server = serve(start_serve, fake_model)
    fake_model.route("fake-fast", [{"content": CONCISE}, {"content": "只保留动词短语的改写"}])

    assert sessions(server) == []

    rewrite(server, "concise")
    rewrite(server, "custom", instruction="只保留动词短语")

    assert sessions(server) == []
    assert list((server.vault / ".ark" / "sessions").glob("*.json")) == []


def test_a_rewrite_leaves_a_running_conversation_untouched(start_serve, fake_model):
    server = serve(start_serve, fake_model)
    chat_turn(server, session_id="sess-1")
    before = _session_snapshot(server, "sess-1")
    assert before["turns"] == 1

    rewrite(server, "expand")

    after = _session_snapshot(server, "sess-1")
    assert after == before
    assert [row["session_id"] for row in sessions(server)] == ["sess-1"]


def _session_snapshot(server, session_id: str) -> dict:
    """The stored conversation's turns and totals: what a rewrite must not disturb."""
    with httpx.Client(headers=server.headers, timeout=30) as client:
        record = client.get(f"{server.base}/v1/sessions/{session_id}").json()
    return {
        "turns": len(record["turns"]),
        "messages": [turn.get("user") for turn in record["turns"]],
        "totals": record.get("totals"),
    }
