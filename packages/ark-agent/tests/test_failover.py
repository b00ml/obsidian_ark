"""`StepFailover`: one model step across the `[primary, *fallbacks]` candidate chain.

The seam is `StepFailover.stream` with an injected `acompletion`: tests script what each
candidate's stream would do (chunks, an empty stream, an HTTP exception mid-call or
mid-stream) and assert the switch order, the hard gate (no replay after the client saw
a business delta), the categories and the usage accounting — all without a network.
"""

import asyncio
from pathlib import Path

from pydantic import BaseModel

from ark_agent.failover import Candidate, StepExhausted, StepFailover, candidates_for
from ark_core.config import load_config


# ----------------------------------------------------------------- fake transport

class FakeDelta(BaseModel):
    content: str | None = None
    reasoning_content: str | None = None
    tool_calls: list | None = None


class FakeChoice(BaseModel):
    index: int = 0
    delta: FakeDelta
    finish_reason: str | None = None


class FakeUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0


class FakeChunk(BaseModel):
    id: str = "chatcmpl-fake"
    object: str = "chat.completion.chunk"
    created: int = 0
    model: str = "fake"
    choices: list[FakeChoice] = []
    usage: FakeUsage | None = None


class FakeFunction(BaseModel):
    name: str = ""
    arguments: str = ""


class FakeToolCall(BaseModel):
    index: int = 0
    id: str | None = None
    function: FakeFunction = FakeFunction()


def text_chunk(text, model="fake"):
    return FakeChunk(model=model, choices=[FakeChoice(delta=FakeDelta(content=text))])


def tool_chunk(name, arguments, call_id="call_1", model="fake"):
    return FakeChunk(
        model=model,
        choices=[FakeChoice(delta=FakeDelta(tool_calls=[FakeToolCall(id=call_id, function=FakeFunction(name=name, arguments=arguments))]))],
    )


def stop_chunk(model="fake", usage=None):
    return FakeChunk(model=model, choices=[FakeChoice(delta=FakeDelta(), finish_reason="stop")], usage=usage)


class FakeStream:
    """One candidate's streamed response, chunk by chunk; an exception entry breaks mid-stream."""

    def __init__(self, chunks):
        self._chunks = list(chunks)

    def __aiter__(self):
        async def gen():
            for chunk in self._chunks:
                if isinstance(chunk, Exception):
                    raise chunk
                yield chunk

        return gen()


class FakeCompletion:
    """Scripted per-model transport: model name -> entries; an entry is chunks or an exception."""

    def __init__(self):
        self.scripts: dict[str, list] = {}
        self.calls: list[dict] = []

    def script(self, model: str, entries: list):
        self.scripts[model] = list(entries)

    async def __call__(self, **kwargs):
        model = kwargs["model"]
        self.calls.append(kwargs)
        entries = self.scripts.get(model, [])
        if not entries:
            raise AssertionError(f"no script for {model!r}")
        entry = entries.pop(0)
        if isinstance(entry, Exception):
            raise entry
        return FakeStream(entry)


def run(chain, fake, messages=None, tools=None):
    """Drive one StepFailover to completion; returns (events, outcome_or_exception)."""

    async def scenario():
        step = StepFailover(chain, acompletion=fake)
        events = []
        try:
            async for kind, payload in step.stream(messages or [{"role": "user", "content": "hi"}], tools=tools):
                events.append((kind, payload))
        except BaseException as e:  # the gate lock re-raises the original error
            return events, e
        return events, step.outcome

    return asyncio.run(scenario())


def litellm_exc(name, message, status=None):
    import litellm

    cls = getattr(litellm.exceptions, name)
    if name == "APIError":
        exc = cls(status if status is not None else 500, message, "openai", "fake")
    else:
        exc = cls(message, model="fake", llm_provider="openai")
    if status is not None and name != "APIError":
        exc.status_code = status
    return exc


def make_config(tmp_path: Path, model_lines: str):
    config_path = tmp_path / "ark.toml"
    config_path.write_text(f'vault = "."\n\n[model]\n{model_lines}\n', encoding="utf-8")
    return load_config(config_path)


# ------------------------------------------------------------------ candidates_for

def test_the_chain_is_primary_then_fallbacks(tmp_path):
    config = make_config(tmp_path, 'chat = "openai/primary"\nchat_api_base = "http://chat/v1"\nfallbacks = ["openai/backup-a", {model = "openai/backup-b", api_base = "http://other/v1"}]')
    assert candidates_for(config, None) == [
        Candidate(model="openai/primary", api_base="http://chat/v1", reasoning_effort=None),
        Candidate(model="openai/backup-a", api_base="http://chat/v1", reasoning_effort=None),
        Candidate(model="openai/backup-b", api_base="http://other/v1", reasoning_effort=None),
    ]


def test_a_tier_route_replaces_the_primary_and_keeps_its_effort(tmp_path):
    config = make_config(tmp_path, 'chat = "openai/primary"\ndeep = "openai/deep"\ndeep_reasoning_effort = "high"\nfallbacks = ["openai/backup"]')
    from ark_agent.routing import resolve_tier

    route = resolve_tier("deep", config)
    chain = candidates_for(config, route)
    assert chain[0] == Candidate(model="openai/deep", api_base=None, reasoning_effort="high")
    assert chain[1].reasoning_effort is None  # the effort belongs to the deep model, not to a backup


def test_an_unconfigured_chat_leaves_only_the_fallbacks(tmp_path):
    config = make_config(tmp_path, 'fallbacks = ["openai/backup"]')
    assert candidates_for(config, None) == [Candidate(model="openai/backup", api_base=None, reasoning_effort=None)]


# --------------------------------------------------------------------- happy path

def test_the_primary_serves_and_the_outcome_carries_the_step():
    fake = FakeCompletion()
    fake.script("openai/primary", [
        [text_chunk("he"), text_chunk("llo", model="openai/primary"), stop_chunk(usage=FakeUsage(prompt_tokens=11, completion_tokens=7))],
    ])
    events, outcome = run([Candidate("openai/primary")], fake)

    kinds = [kind for kind, _ in events]
    assert kinds == ["chunk", "chunk", "chunk"]
    assert outcome.model == "openai/primary"
    assert outcome.text == "hello"
    assert (outcome.prompt_tokens, outcome.completion_tokens) == (11, 7)
    assert outcome.switches == []


def test_the_request_is_a_single_streaming_call_without_retries():
    fake = FakeCompletion()
    fake.script("openai/primary", [[text_chunk("ok")]])
    tools = [{"type": "function", "function": {"name": "read"}}]
    run([Candidate("openai/primary", api_base="http://chat/v1")], fake, tools=tools)

    (call,) = fake.calls
    assert call["model"] == "openai/primary"
    assert call["api_base"] == "http://chat/v1"
    assert call["tools"] == tools
    assert call["stream"] is True
    assert call["num_retries"] == 0


def test_tool_call_deltas_accumulate_into_the_outcome():
    fake = FakeCompletion()
    fake.script("openai/primary", [
        [tool_chunk("read", '{"path": "a.md"}'), stop_chunk()],
    ])
    _, outcome = run([Candidate("openai/primary")], fake)

    assert outcome.tool_calls == [{"id": "call_1", "type": "function", "function": {"name": "read", "arguments": '{"path": "a.md"}'}}]


def test_reasoning_travels_with_the_step():
    fake = FakeCompletion()
    fake.script("openai/primary", [
        [FakeChunk(choices=[FakeChoice(delta=FakeDelta(reasoning_content="thinking"))]), text_chunk("answer"), stop_chunk()],
    ])
    _, outcome = run([Candidate("openai/primary")], fake)

    assert outcome.reasoning == "thinking"
    assert outcome.text == "answer"


# --------------------------------------------------------------------- failover

def test_a_503_on_the_primary_hands_the_step_to_the_fallback():
    fake = FakeCompletion()
    fake.script("openai/primary", [litellm_exc("ServiceUnavailableError", "upstream down", status=503)])
    fake.script("openai/backup", [[text_chunk("from backup", model="openai/backup"), stop_chunk()]])
    events, outcome = run([Candidate("openai/primary"), Candidate("openai/backup")], fake)

    assert outcome.model == "openai/backup"
    assert outcome.text == "from backup"
    (switch,) = [payload for kind, payload in events if kind == "failover"]
    assert switch["failed_model"] == "openai/primary"
    assert switch["category"] == "upstream"
    assert switch["next_model"] == "openai/backup"
    assert outcome.switches == [switch]
    assert len(fake.calls) == 2


def test_a_429_is_recorded_as_rate_limit():
    fake = FakeCompletion()
    fake.script("openai/primary", [litellm_exc("RateLimitError", "quota", status=429)])
    fake.script("openai/backup", [[text_chunk("ok"), stop_chunk()]])
    events, outcome = run([Candidate("openai/primary"), Candidate("openai/backup")], fake)

    (switch,) = [payload for kind, payload in events if kind == "failover"]
    assert switch["category"] == "rate_limit"


def test_an_empty_reply_switches_to_the_next_candidate():
    fake = FakeCompletion()
    fake.script("openai/primary", [[stop_chunk()]])  # stream ends, nothing to show
    fake.script("openai/backup", [[text_chunk("real answer"), stop_chunk()]])
    events, outcome = run([Candidate("openai/primary"), Candidate("openai/backup")], fake)

    (switch,) = [payload for kind, payload in events if kind == "failover"]
    assert switch["category"] == "empty"
    assert outcome.text == "real answer"
    assert len(fake.calls) == 2


def test_an_empty_reply_that_still_reported_usage_is_charged():
    fake = FakeCompletion()
    fake.script("openai/primary", [[stop_chunk(usage=FakeUsage(prompt_tokens=5, completion_tokens=0))]])
    fake.script("openai/backup", [[text_chunk("ok"), stop_chunk(usage=FakeUsage(prompt_tokens=3, completion_tokens=2))]])
    _, outcome = run([Candidate("openai/primary"), Candidate("openai/backup")], fake)

    assert (outcome.prompt_tokens, outcome.completion_tokens) == (8, 2)


def test_a_mid_stream_break_before_any_content_switches_candidates():
    fake = FakeCompletion()
    # heartbeats and an empty role delta: nothing the client would read as an answer
    fake.script("openai/primary", [[stop_chunk(), litellm_exc("MidStreamFallbackError", "stream broke")]])
    fake.script("openai/backup", [[text_chunk("ok"), stop_chunk()]])
    events, outcome = run([Candidate("openai/primary"), Candidate("openai/backup")], fake)

    assert outcome.text == "ok"
    (switch,) = [payload for kind, payload in events if kind == "failover"]
    assert switch["category"] == "network"


# ------------------------------------------------------------------- the hard gate

def test_a_break_after_the_first_business_delta_never_replays():
    fake = FakeCompletion()
    fake.script("openai/primary", [[text_chunk("hello"), litellm_exc("MidStreamFallbackError", "broke mid-stream")]])
    fake.script("openai/backup", [[text_chunk("REPLAY")]])
    events, error = run([Candidate("openai/primary"), Candidate("openai/backup")], fake)

    assert isinstance(error, Exception) and not isinstance(error, StepExhausted)
    assert len(fake.calls) == 1  # the fallback was never asked
    assert [payload for kind, payload in events if kind == "failover"] == []
    texts = [payload["choices"][0]["delta"].get("content") for kind, payload in events if kind == "chunk"]
    assert texts == ["hello"]


def test_a_break_after_a_tool_call_is_also_locked():
    fake = FakeCompletion()
    fake.script("openai/primary", [[tool_chunk("read", "{}"), litellm_exc("MidStreamFallbackError", "broke")]])
    fake.script("openai/backup", [[text_chunk("REPLAY")]])
    _, error = run([Candidate("openai/primary"), Candidate("openai/backup")], fake)

    assert not isinstance(error, StepExhausted)
    assert len(fake.calls) == 1


def test_a_break_after_reasoning_only_is_also_locked():
    """Reasoning reaches the panel too: replaying it would show the monologue twice."""
    fake = FakeCompletion()
    fake.script("openai/primary", [
        [FakeChunk(choices=[FakeChoice(delta=FakeDelta(reasoning_content="monologue"))]), litellm_exc("MidStreamFallbackError", "broke")],
    ])
    fake.script("openai/backup", [[text_chunk("REPLAY")]])
    _, error = run([Candidate("openai/primary"), Candidate("openai/backup")], fake)

    assert not isinstance(error, StepExhausted)
    assert len(fake.calls) == 1


# ------------------------------------------------------- deterministic dead ends

def test_an_auth_error_is_not_retried_on_the_fallback():
    fake = FakeCompletion()
    fake.script("openai/primary", [litellm_exc("AuthenticationError", "bad key", status=401)])
    fake.script("openai/backup", [[text_chunk("REPLAY")]])
    _, error = run([Candidate("openai/primary"), Candidate("openai/backup")], fake)

    assert isinstance(error, StepExhausted)
    assert len(fake.calls) == 1
    assert "auth" in str(error)


def test_an_exhausted_chain_names_every_attempt():
    fake = FakeCompletion()
    fake.script("openai/primary", [litellm_exc("ServiceUnavailableError", "down", status=503)])
    fake.script("openai/backup", [[stop_chunk()]])  # empty reply: also a dead end
    _, error = run([Candidate("openai/primary"), Candidate("openai/backup")], fake)

    assert isinstance(error, StepExhausted)
    assert "openai/primary" in str(error) and "upstream" in str(error)
    assert "openai/backup" in str(error) and "empty" in str(error)


# ------------------------------------------------------------------- chunk order

def test_chunks_of_the_serving_attempt_arrive_in_stream_order():
    fake = FakeCompletion()
    fake.script("openai/primary", [
        [stop_chunk(), text_chunk("first business"), text_chunk(" and more"), stop_chunk()],
    ])
    events, outcome = run([Candidate("openai/primary")], fake)

    chunks = [payload for kind, payload in events if kind == "chunk"]
    texts = [c["choices"][0]["delta"].get("content") for c in chunks]
    assert texts == [None, "first business", " and more", None]
    assert outcome.text == "first business and more"


# --------------------------------------------------- think blocks mixed into content

def chunk_texts(events):
    return [payload["choices"][0]["delta"].get("content") for kind, payload in events if kind == "chunk"]


def chunk_monologues(events):
    return [payload["choices"][0]["delta"].get("reasoning_content") for kind, payload in events if kind == "chunk"]


def test_a_think_block_in_content_is_scrubbed_and_rides_the_reasoning_channel():
    """`<think>` tags split across chunks: the monologue never reaches the answer text,
    the bubble's reasoning channel does, and the outcome keeps both straight."""
    fake = FakeCompletion()
    fake.script("openai/primary", [
        [text_chunk("<thi"), text_chunk("nk>内心独白</thi"), text_chunk("nk>正式"), text_chunk("答案"), stop_chunk()],
    ])
    events, outcome = run([Candidate("openai/primary")], fake)

    texts = chunk_texts(events)
    assert "".join(t or "" for t in texts) == "正式答案"
    assert not any("<think" in (t or "") or "内心独白" in (t or "") for t in texts)
    monologue = "".join(m or "" for m in chunk_monologues(events))
    assert "内心独白" in monologue
    assert outcome.text == "正式答案"
    assert outcome.reasoning == "内心独白"


def test_a_pure_think_stream_is_an_empty_reply_and_switches_candidates():
    """The gate reads the filtered text: a stream that is all monologue says nothing
    business, so the chain treats it as an empty reply and hands over."""
    fake = FakeCompletion()
    fake.script("openai/primary", [[text_chunk("<thi"), text_chunk("nk>独白</th"), text_chunk("ink>")]])
    fake.script("openai/backup", [[text_chunk("real answer", model="openai/backup"), stop_chunk()]])
    events, outcome = run([Candidate("openai/primary"), Candidate("openai/backup")], fake)

    (switch,) = [payload for kind, payload in events if kind == "failover"]
    assert switch["category"] == "empty"
    assert outcome.text == "real answer"
    assert len(fake.calls) == 2
    assert "".join(t or "" for t in chunk_texts(events)) == "real answer"


def test_a_partial_tag_at_stream_end_is_flushed_as_business_text():
    """An answer ending in a bare `<` is one character of answer, not a broken tag."""
    fake = FakeCompletion()
    fake.script("openai/primary", [[text_chunk("答案 x "), text_chunk("<"), stop_chunk()]])
    events, outcome = run([Candidate("openai/primary")], fake)

    assert "".join(t or "" for t in chunk_texts(events)) == "答案 x <"
    assert outcome.text == "答案 x <"


def test_an_answer_followed_by_an_unclosed_think_block_keeps_both_straight():
    """Business text first, then an unclosed `<think>`: the answer served, the tail is
    monologue and lands in the reasoning lane, never in the answer text."""
    fake = FakeCompletion()
    fake.script("openai/primary", [[text_chunk("结论"), text_chunk("<think>还没想完的"), stop_chunk()]])
    events, outcome = run([Candidate("openai/primary")], fake)

    assert "".join(t or "" for t in chunk_texts(events)) == "结论"
    assert "还没想完的" in "".join(m or "" for m in chunk_monologues(events))
    assert outcome.text == "结论"
    assert "还没想完的" in outcome.reasoning
