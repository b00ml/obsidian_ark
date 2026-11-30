"""The 微伴写 fast track: one selected passage in, one rewritten suggestion out.

This is the whole of `POST /v1/creation/inline` that is not HTTP plumbing. It is
deliberately *not* the agent loop: no conversation, no tools, no steps, no session store.

What it shares with the loop is everything a model call must never skip:

- the tier route (`ark_agent.routing.resolve_tier`, always `ModelTier.FAST`): a configured
  fast model serves, an unconfigured one falls back to the conversation model and the
  response says so (`fallback_from`), so the panel can label which model answered;
- the budget gate (`UsageTracker.check_budget`): `[budget.agent]` unset means the call is
  allowed and metered; a configured session or daily limit that is already spent refuses
  *before* the request leaves the process, so a refusal costs no tokens;
- the `<think>` purge (`ark_core.thinking`): a reasoning model's monologue is not a rewrite,
  and a suggestion a writer might accept must never contain it.

The prompt is one system sentence plus the ask, so a `custom` instruction cannot be read as
a system prompt override: the instruction is always user content, never a role.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from ark_core.thinking import strip_think_blocks

from ark_agent.contracts import InlineRewriteAction, InlineRewriteUsage
from ark_agent.routing import resolve_tier

#: How much surrounding text one rewrite may carry, per side. Enough to match tone across a
#: paragraph boundary, small enough that a long note around a one-line selection never turns
#: a 0.5s rewrite into a large request.
CONTEXT_CHAR_LIMIT = 300

#: The one ask per preset action. `custom` has no entry: its ask is the user's instruction.
_ACTION_ASKS: dict[InlineRewriteAction, str] = {
    InlineRewriteAction.CONCISE: (
        "把这段文字改得更精简：删掉可省的修饰和重复，保留全部事实与语气，长度明显短于原文。"
    ),
    InlineRewriteAction.POLISH: (
        "把这段文字改得更自然：理顺语序与衔接，语气保持原样，不要添加原文没有的信息。"
    ),
    InlineRewriteAction.EXPAND: (
        "把这段文字扩写：在不编造事实的前提下补充必要的说明与过渡，使表达更完整清楚。"
    ),
}

#: The standing instruction, kept separate from the ask so a `custom` instruction can never
#: displace it.
_SYSTEM_PROMPT = (
    "你是中文写作助手。用户会给你一段待改写的文字。"
    "只输出改写后的文字本身：不要解释、不要加引号、不要 Markdown 代码围栏、不要列出改写要点。"
    "保持原文的语言（中文就还是中文），不要编造原文没有的事实。"
)


@dataclass(frozen=True)
class RewriteOutcome:
    """One finished rewrite: the suggestion, who served it, and what it cost."""

    rewritten: str
    model: str
    fallback_from: str | None
    usage: InlineRewriteUsage | None


class RewriteRefused(Exception):
    """The rewrite was refused before (or instead of) producing a suggestion.

    `status` is the HTTP code the route answers with: 429 for an exhausted budget, 503 when
    no model is configured, 502 when the model answered with nothing usable. The message is
    already a sentence a person can act on.
    """

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def clip_context(text: str | None) -> str | None:
    """The tail or head of a surrounding paragraph, capped at `CONTEXT_CHAR_LIMIT`.

    Whitespace-only context is no context at all, so a panel that always sends both fields
    produces exactly the same prompt as one that sends neither.
    """
    if text is None:
        return None
    trimmed = text.strip()
    return trimmed[:CONTEXT_CHAR_LIMIT] or None


def build_ask(action: InlineRewriteAction, instruction: str | None) -> str:
    """The user-content ask for one action: the preset sentence, or the custom instruction."""
    if action == InlineRewriteAction.CUSTOM:
        # The request model guarantees a non-blank instruction for `custom`; this guard is
        # the module's own contract for a caller that builds an ask directly.
        assert instruction, "custom action needs an instruction"
        return instruction.strip()
    return _ACTION_ASKS[action]


def build_messages(
    *,
    text: str,
    action: InlineRewriteAction,
    instruction: str | None = None,
    context_before: str | None = None,
    context_after: str | None = None,
    note_path: str | None = None,
) -> list[dict]:
    """The exact `messages` one rewrite sends, so the wire is auditable and testable.

    The passage to rewrite is fenced and labelled; the surrounding context is labelled as
    reference and explicitly excluded from the output. That separation is what stops a model
    from rewriting the paragraph around the selection.
    """
    parts = [f"【任务】\n{build_ask(action, instruction)}"]
    if note_path:
        parts.append(f"【所处笔记】\n{note_path}")
    before = clip_context(context_before)
    after = clip_context(context_after)
    if before:
        parts.append(f"【上文（仅作语气参考，不要改写，也不要出现在输出里）】\n{before}")
    if after:
        parts.append(f"【下文（仅作语气参考，不要改写，也不要出现在输出里）】\n{after}")
    parts.append(f"【待改写的文字】\n{text}")
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


def _usage_of(response, tracker, session_id: str) -> InlineRewriteUsage | None:
    """The spend upstream reported, recorded against the budget and returned for the panel."""
    usage = response.get("usage") if isinstance(response, dict) else getattr(response, "usage", None)
    if not usage:
        return None
    if isinstance(usage, dict):
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        total = int(usage.get("total_tokens") or 0) or prompt + completion
    else:
        prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion = int(getattr(usage, "completion_tokens", 0) or 0)
        total = int(getattr(usage, "total_tokens", 0) or 0) or prompt + completion
    tracker.add_tokens(session_id, total)
    return InlineRewriteUsage(prompt=prompt, completion=completion, total=total)


async def rewrite(
    request,
    *,
    config,
    tracker,
    session_id: str,
    complete=None,
) -> RewriteOutcome:
    """Serve one `POST /v1/creation/inline` body: the whole non-HTTP path.

    `session_id` scopes the *budget*, not a conversation: an inline rewrite has no session
    of its own, so it is charged to the calling panel's scope (see `budget`, above) and
    never creates or appends a session record.

    `complete` is the model call, injectable so a test can prove the refusal path without a
    live endpoint; production passes nothing and gets LiteLLM.
    """
    route = resolve_tier("fast", config)
    if not route.model:
        raise RewriteRefused(503, "没有可用的模型：ark.toml 的 [model] 里至少要有 chat。")

    allowed, reason = tracker.check_budget(
        session_id, config.agent_session_tokens, config.agent_daily_tokens
    )
    if not allowed:
        raise RewriteRefused(429, reason)

    call = complete or _litellm_completion
    messages = build_messages(
        text=request.text,
        action=request.action,
        instruction=request.instruction,
        context_before=request.context_before,
        context_after=request.context_after,
        note_path=request.note_path,
    )
    try:
        response = await call(route.model, route.api_base, messages)
    except Exception as error:
        raise RewriteRefused(502, f"改写请求失败：{error}") from error

    usage = _usage_of(response, tracker, session_id)
    message = response.choices[0].message
    content = getattr(message, "content", None) or ""
    # A reasoning model's monologue is not a suggestion: strip it before anyone sees it.
    rewritten = strip_think_blocks(content).strip()
    if not rewritten:
        raise RewriteRefused(502, "模型没有返回可用的改写结果，请重试。")
    return RewriteOutcome(
        rewritten=rewritten,
        model=route.model,
        fallback_from="fast" if route.fallback else None,
        usage=usage,
    )


async def _litellm_completion(model: str, api_base: str | None, messages: list[dict]):
    """One non-streaming call. Imported lazily: startup without a model stays cheap."""
    import litellm  # noqa: PLC0415 - deliberate: keeps LiteLLM's price-map fetch off startup

    return await litellm.acompletion(
        model=model,
        messages=messages,
        stream=False,
        api_base=api_base,
        api_key=None,
    )


def describe_request(request) -> str:
    """The one-line request summary a log or trace may carry — never the passage itself."""
    return json.dumps(
        {"action": request.action.value, "chars": len(request.text), "note_path": request.note_path},
        ensure_ascii=False,
    )
