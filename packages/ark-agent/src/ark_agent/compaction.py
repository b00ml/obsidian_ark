"""Dynamic watermark compaction: early completed turns become one validated summary.

A long session eventually outgrows the model's context window. The deterministic part is
decided here without asking any model: the watermark (`[model] context_window` scaled by
`[agent] compact_threshold_ratio`), which early *completed* turns may be replaced (always
keeping the system area, the current turn and the most recent turns), which model compresses
(`fast` -> `extract` -> `chat`), and whether a reply may serve as the summary at all.

The reply is validated in three strict levels after the shared `<think>` sanitizer has run:

1. structure — every required section of the summary format is present;
2. substance — the cleaned body is non-trivial and genuinely shorter than what it replaces;
3. honesty — no refusal / cannot-complete wording ("我无法", "I cannot", "as an AI", ...).

Any failed level, an exhausted budget or a model error leaves the original messages untouched:
compaction never degrades a working conversation into an empty string or a refusal. It only
ever rewrites the in-memory conversation buffer — the session file and traces on disk are
evidence, not scratch space.
"""

from __future__ import annotations

from typing import Any

from ark_core.context import estimate_tokens
from ark_core.thinking import strip_think_blocks

#: `[agent] compact_threshold_ratio` when the vault names none.
DEFAULT_THRESHOLD_RATIO = 0.75
#: The ratio must land in `(0.3, 0.95]`: below that the summary is asked for far too often,
#: above it the window is gone before compression ever triggers.
RATIO_FLOOR = 0.3
RATIO_CEILING = 0.95
#: The completed turns a compaction always keeps whole, next to the current one.
KEEP_RECENT_TURNS = 2

REQUIRED_SECTIONS = ("已讨论结论", "关键笔记路径", "用户偏好与约定", "未完成事项")
#: The minimum substance a summary must carry to be worth replacing real turns with.
MIN_SUMMARY_CHARS = 24
REFUSAL_PATTERNS = ("我无法", "我不能", "抱歉，不能", "无法完成", "I cannot", "I can't", "as an AI")

#: The compression input is a projection, not a second full history: per-receipt and total caps.
MAX_RECEIPT_CHARS = 400
MAX_INPUT_CHARS = 24000
#: Per tool call the estimate charges a fixed protocol overhead on top of its name and arguments.
TOOL_CALL_OVERHEAD_TOKENS = 4

SUMMARY_MARKER = "[历史压缩摘要]"
SUMMARY_PROMPT = """你是会话历史压缩助手。下面是一次长会话早期已完成轮次的对话记录（用户消息、\
助手结论与关键工具回执锚点）。把它们压缩成一份供后续对话继续使用的结构化摘要。

规则：
- 只输出以下四个小节的 Markdown，不要任何前置说明、解释或代码围栏；
## 已讨论结论
## 关键笔记路径
## 用户偏好与约定
## 未完成事项
- 每个小节用简短的列表项；某个小节没有内容就写（无）；
- 保留已经讨论出的结论、用户表达的偏好与约定、涉及的关键笔记路径、以及尚未完成的事项；
- 绝不复述工具返回正文，绝不编造没有依据的内容。

## 待压缩的早期对话
__CONVERSATION__
"""


def watermark(context_window: int, ratio: float) -> int:
    """The estimated-token level a projection must pass before compression is considered."""
    return int(context_window * ratio)


def estimate_view_tokens(view: list[dict]) -> int:
    """The projection's size in estimated tokens (CJK character 1, anything else 4 per token)."""
    total = 0
    for message in view:
        total += estimate_tokens(str(message.get("content") or ""))
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            total += TOOL_CALL_OVERHEAD_TOKENS
            total += estimate_tokens(str(function.get("name") or ""))
            total += estimate_tokens(str(function.get("arguments") or ""))
    return total


def plan(messages: list[dict], *, keep_recent_turns: int = KEEP_RECENT_TURNS) -> tuple[int, int] | None:
    """The `[start, end)` slice of early completed turns a compression may replace, or None.

    A turn starts at a user message; a completed turn also carries an assistant reply. The
    current turn (the last segment) and the most recent `keep_recent_turns` completed turns
    are always protected; anything incomplete (a question that errored out) is never touched.
    """
    starts = [index for index, message in enumerate(messages) if message.get("role") == "user"]
    if not starts:
        return None
    ends = [*starts[1:], len(messages)]
    segments = list(zip(starts, ends))
    completed = [
        (start, end)
        for start, end in segments[:-1]
        if any(messages[index].get("role") == "assistant" for index in range(start, end))
    ]
    early = completed[: max(0, len(completed) - keep_recent_turns)]
    if not early:
        return None
    return early[0][0], early[-1][1]


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render_input(early: list[dict]) -> str:
    """The early turns as a clipped transcript: what was said and which tools ran, not the bodies."""
    lines: list[str] = []
    for message in early:
        role = message.get("role")
        content = str(message.get("content") or "").strip()
        if role == "user":
            lines.append(f"用户：{content}")
        elif role == "assistant":
            calls = message.get("tool_calls") or []
            label = f"助手（发起 {len(calls)} 个工具调用）：" if calls else "助手："
            lines.append(label + content)
        elif role == "tool":
            lines.append(f"工具回执：{_clip(content, MAX_RECEIPT_CHARS)}")
    return _clip("\n".join(lines), MAX_INPUT_CHARS)


def build_prompt(early: list[dict]) -> str:
    """The compression prompt: the required four-section shape over the clipped transcript."""
    return SUMMARY_PROMPT.replace("__CONVERSATION__", render_input(early))


def validate(text: str, replaced_tokens: int) -> tuple[str | None, str | None]:
    """The three checks over the model's reply; the cleaned summary, or (None, why it failed).

    The reply is sanitized through the shared `<think>` scrubber first, so a reasoning model's
    monologue is never validated (or spliced) as if it were the summary itself. "Shorter" is
    measured in estimated tokens, not characters: an English original is ~4 characters per
    token, so a character comparison would call an English summary "no compression" that is
    half the size in tokens — and would wave through a CJK-dense one that is not.
    """
    cleaned = strip_think_blocks(text or "").strip()
    if cleaned == "":
        return None, "empty reply"
    missing = [section for section in REQUIRED_SECTIONS if section not in cleaned]
    if missing:
        return None, "the reply is missing the section(s): " + ", ".join(missing)
    if len(cleaned) < MIN_SUMMARY_CHARS:
        return None, f"the reply carries no substance ({len(cleaned)} characters)"
    cleaned_tokens = estimate_tokens(cleaned)
    if cleaned_tokens >= replaced_tokens:
        return None, f"the reply is not shorter than what it replaces ({cleaned_tokens} >= {replaced_tokens} estimated tokens)"
    lowered = cleaned.lower()
    for pattern in REFUSAL_PATTERNS:
        if pattern.lower() in lowered:
            return None, f"the reply carries a refusal wording: {pattern}"
    return cleaned, None


def summary_message(summary: str) -> dict:
    """The buffer message that stands in for the compressed turns."""
    return {"role": "assistant", "content": f"{SUMMARY_MARKER}\n\n{summary}"}


def splice(messages: list[dict], start: int, end: int, summary: dict) -> list[dict]:
    """The buffer with `[start, end)` replaced by the summary message; the input list is untouched."""
    return [*messages[:start], summary, *messages[end:]]


def resolve_model(config: Any) -> tuple[str | None, str | None]:
    """(model, api_base) for one compression call: `fast`, then `extract`, then the chat model.

    A tier without its own endpoint is served from the chat model's, the same rule the tier
    routing applies. `(None, None)` says no model is configured at all — compaction is skipped.
    """
    if getattr(config, "fast_model", None):
        return config.fast_model, config.fast_api_base or config.chat_api_base
    if getattr(config, "extract_model", None):
        return config.extract_model, config.extract_api_base or config.chat_api_base
    return config.chat_model, config.chat_api_base
