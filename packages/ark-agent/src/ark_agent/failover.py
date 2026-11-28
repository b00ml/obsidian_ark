"""Pre-first-delta failover: one model step across the `[primary, *fallbacks]` chain.

The loop's model calls go through one wrapper, so the failover rules live in exactly
one place (spec §6「流式前自动容灾」):

- Before any business delta reached the client, a retryable failure — 429, 5xx,
  connection/timeout errors, or a stream that ended without content and without tool
  calls — hands the step to the next candidate in the chain, recorded as an
  `ark.failover` event for the panel and a trace entry for the trajectory.
- Client-side configuration and authentication errors (4xx except 429) are deterministic
  dead ends: the chain stops, no candidate is retried blindly, and the error names every
  attempt that was made.
- The hard gate: once a business delta — answer text, a tool call, or reasoning the
  panel is already showing — has been forwarded downstream, this step is locked. A
  stream that breaks afterwards propagates its error to the loop's existing error path;
  a candidate is never replayed over what the user already saw.

Usage only counts what upstream actually reported: an attempt that died before its final
chunk contributes nothing, an empty reply that did report usage does. Budget accounting
in the loop reads the totals off the finished step, exactly as before.
"""

from dataclasses import dataclass, field
from time import perf_counter
from typing import AsyncIterator

import litellm

from ark_core.config import Config
from ark_core.probe import classify_exception

from ark_agent.routing import RouteDecision
from .run_log import redact

#: Categories a failed candidate can be recorded under. Only the first five hand the
#: step to the next candidate; the rest are deterministic dead ends.
RETRYABLE_CATEGORIES = frozenset({"rate_limit", "upstream", "network", "timeout", "empty"})

_DETAIL_CAP = 300


@dataclass(frozen=True)
class Candidate:
    """One attempt: a model name, the endpoint it is served from, and (deep only) how hard."""

    model: str
    api_base: str | None = None
    reasoning_effort: str | None = None


def candidates_for(config: Config, route: RouteDecision | None) -> list[Candidate]:
    """The step's candidate chain: the resolved tier first, then `[model] fallbacks`.

    A fallback written as a bare model name is served from the chat model's own endpoint
    (the one this vault is known to reach), and none of them carry the deep tier's
    reasoning effort — that setting describes how the deep model thinks, not a backup.
    """
    primary = None
    if route is not None and route.model is not None:
        primary = Candidate(model=route.model, api_base=route.api_base, reasoning_effort=route.reasoning_effort)
    elif config.chat_model:
        primary = Candidate(model=config.chat_model, api_base=config.chat_api_base)
    chain = [primary] if primary is not None else []
    chain.extend(
        Candidate(model=entry.model, api_base=entry.api_base or config.chat_api_base)
        for entry in config.model_fallbacks
    )
    return chain


@dataclass
class StepOutcome:
    """What the serving attempt produced, plus what every attempt actually spent."""

    model: str
    text: str = ""
    reasoning: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    duration_ms: int = 0
    switches: list[dict] = field(default_factory=list)


class StepExhausted(Exception):
    """Every candidate failed before the first business delta; the message names each attempt."""


def _detail(exc: BaseException) -> str:
    """The redacted, capped one-line story of a candidate's failure."""
    return redact(f"{type(exc).__name__}: {exc}")[:_DETAIL_CAP]


def _record(failed: Candidate, category: str, detail: str, nxt: Candidate | None, at: str) -> dict:
    return {
        "failed_model": failed.model,
        "category": category,
        "detail": detail,
        "next_model": nxt.model if nxt is not None else None,
        "at": at,
    }


def _summary(failures: list[tuple[Candidate, str, str]]) -> str:
    """The clear error an exhausted chain raises: what was tried, what each returned."""
    attempts = " → ".join(f"{candidate.model}（{category}: {detail}）" for candidate, category, detail in failures)
    return f"主模型与备选模型全部未能完成本步（{attempts}）。请检查模型配置或稍后重试。"


class StepFailover:
    """One model step: try `chain` in order until an attempt reaches the client."""

    def __init__(self, chain: list[Candidate], *, acompletion=None):
        self.chain = list(chain)
        self._acompletion = acompletion or litellm.acompletion
        self.outcome: StepOutcome | None = None

    async def stream(self, messages: list[dict], *, tools: list | None = None) -> AsyncIterator[tuple[str, dict]]:
        """Yield ("chunk", data) for the serving attempt and ("failover", record) at each switch.

        Chunks before the first business delta are held back, so a candidate that dies
        or comes back empty leaves nothing behind for the client to see; they flush the
        moment business content appears — which is also the moment the hard gate locks.
        After the stream, `self.outcome` carries the serving attempt's message and the
        usage every attempt reported. An exhausted chain raises `StepExhausted`; a break
        after the gate locked re-raises the original error.
        """
        from datetime import datetime, timezone

        started = perf_counter()
        failures: list[tuple[Candidate, str, str]] = []
        records: list[dict] = []
        if not self.chain:
            raise StepExhausted("没有可调用的模型：[model] chat 未配置，也没有配置 fallbacks。")
        prompt_tokens = completion_tokens = 0

        for index, candidate in enumerate(self.chain):
            nxt = self.chain[index + 1] if index + 1 < len(self.chain) else None
            text_parts: list[str] = []
            reasoning_parts: list[str] = []
            tool_calls: list[dict] = []
            serving = False  # this attempt has flushed to the client: the gate is locked
            buffered: list[dict] = []
            try:
                kwargs = {}
                if candidate.reasoning_effort:
                    kwargs["reasoning_effort"] = candidate.reasoning_effort
                response = await self._acompletion(
                    model=candidate.model,
                    messages=messages,
                    tools=tools,
                    stream=True,
                    api_base=candidate.api_base,
                    api_key=None,
                    stream_options={"include_usage": True},
                    num_retries=0,
                    **kwargs,
                )
                async for chunk in response:
                    usage = getattr(chunk, "usage", None)
                    if usage:
                        prompt_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
                        completion_tokens += int(getattr(usage, "completion_tokens", 0) or 0)
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta
                    content = delta.content
                    thought = getattr(delta, "reasoning_content", None)
                    tool_deltas = getattr(delta, "tool_calls", None)
                    # Any of these is already in front of the user's eyes: a replay of it
                    # would show the answer (or the monologue) twice, so it locks the gate.
                    business = bool(content) or bool(tool_deltas) or bool(thought)
                    data = {
                        "id": chunk.id,
                        "object": "chat.completion.chunk",
                        "created": chunk.created,
                        "model": chunk.model,
                        "choices": [
                            {
                                "index": 0,
                                "delta": delta.model_dump(exclude_none=True),
                                "finish_reason": chunk.choices[0].finish_reason,
                            }
                        ],
                    }
                    if business:
                        for held_back in buffered:
                            yield "chunk", held_back
                        buffered = []
                        serving = True
                    if serving:
                        yield "chunk", data
                    else:
                        buffered.append(data)
                    if content:
                        text_parts.append(content)
                    if thought:
                        reasoning_parts.append(thought)
                    if tool_deltas:
                        for tc in tool_deltas:
                            while len(tool_calls) <= tc.index:
                                tool_calls.append({"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
                            if tc.id:
                                tool_calls[tc.index]["id"] = tc.id
                            if tc.function.name:
                                tool_calls[tc.index]["function"]["name"] = tc.function.name
                            if tc.function.arguments:
                                tool_calls[tc.index]["function"]["arguments"] += tc.function.arguments
            except Exception as e:
                if serving:
                    # The hard gate: the client already saw this attempt. The loop's own
                    # error path takes it from here; no candidate is replayed over it.
                    raise
                category = classify_exception(e)
                failures.append((candidate, category, _detail(e)))
                if nxt is not None and category in RETRYABLE_CATEGORIES:
                    record = _record(candidate, category, _detail(e), nxt, datetime.now(timezone.utc).isoformat())
                    records.append(record)
                    yield "failover", record
                    continue
                # A dead end (auth, not_found, config) or the last candidate: the chain stops
                # here, and the error names every attempt instead of retrying the hopeless one.
                raise StepExhausted(_summary(failures)) from e
            if serving:
                self.outcome = StepOutcome(
                    model=candidate.model,
                    text="".join(text_parts),
                    reasoning="".join(reasoning_parts),
                    tool_calls=tool_calls,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    duration_ms=int((perf_counter() - started) * 1000),
                    switches=records,
                )
                return
            # The stream ended politely but said nothing: an empty reply is a failure like any other.
            category = "empty"
            failures.append((candidate, category, "流正常结束但没有返回任何内容或工具调用"))
            if nxt is not None:
                record = _record(candidate, category, "流正常结束但没有返回任何内容或工具调用", nxt, datetime.now(timezone.utc).isoformat())
                records.append(record)
                yield "failover", record
                continue
            raise StepExhausted(_summary(failures))
        raise StepExhausted(_summary(failures))  # pragma: no cover - the loop returns or raises above
