"""Memory extraction: one model call on a checkpoint's `excerpt`, written as `inferred` entries.

The call goes through LiteLLM, which reads each provider's API key from the standard environment
variable (`ark serve` loads the vault's `.env` into the environment at startup). The outcome is
`done`, `skipped` or `failed`; none of them can undo the checkpoint, which is already committed.
The daily token count lives in `.ark/extract-usage.json`, derived state that is not in git.
"""

import json
import os
import re
import threading
from dataclasses import dataclass
from datetime import date
from typing import Any

from ark_core.config import Config
from ark_core.context import estimate_tokens
from ark_core.history import WRITE_LOCK, commit_paths
from ark_core.memory import FEEDBACK_REL, _entry_rel, _now, entry_texts, new_id, save_entry
from ark_core.thinking import strip_think_blocks

TIMEOUT_SECONDS = 30
# Only tests shorten the timeout, to avoid waiting 30 seconds for a hung fake model.
TIMEOUT_ENV = "ARK_EXTRACT_TIMEOUT_SECONDS"
MEMORY_TOKENS = 2000
USAGE_FILE = "extract-usage.json"
KINDS = ("preference", "fact", "decision", "person", "project")
# Held from the budget check through the spend: concurrent checkpoints take turns, so each
# one sees the previous one's usage and the budget is checked before every call.
_USAGE_LOCK = threading.Lock()
NO_DAILY_LIMIT = (
    "no [budget.extract] daily_tokens is configured in ark.toml; the call does not run without a limit"
)

PROMPT = """从下列用户原话摘录中提取长期记忆候选。只保留用户亲口说出、可能跨话题长期复用的偏好、背景、\
决策原则和关系（与谁、与什么项目、与什么约定）。不要提取一次性要求、当前话题里的假设和下一步、\
助手的总结、工具结果、笔记或文章内容、推测或礼貌话。\
下面的"已有记忆"已经记下，不要重复。

以下三类必须返回空候选数组 []，不要为了凑数把它们改写成偏好：
- 一次性临时任务指令："帮我查一下今天的天气""把这段翻译成英文""再跑一次"——只对这一次有效；
- 寒暄与客套："谢谢""你好""辛苦了"——不含任何长期信息；
- 对外部文章的客观转述："这篇文章说……""书里提到……"——那是作者的观点，不是用户的偏好；
  只有用户明确表态自己采纳或认同了其中某条原则，才可提炼，且 quote 须是他表态的那句话。

每条候选包含：
- text：一句完整的陈述，用第三人称（"用户……"）；
- kind：preference、fact、decision、person、project 之一；
- quote：支持它的原话，必须逐字取自摘录。

只输出严格的 JSON 数组，例如 [{{"text": "...", "kind": "preference", "quote": "..."}}]，不要解释、Markdown 围栏或额外字段。没有合格候选时输出 []。

## 已有记忆
{memory}

{rejected}## 用户原话摘录
{excerpt}
"""

REJECT_ACTIONS = ("reject", "downgrade")
# The negative examples are a separate budget from MEMORY_TOKENS: they steer the call, they are not context.
REJECTED_ENTRIES = 15
REJECTED_TOKENS = 600
REJECTED_HEADING = "## 历史否决反例（勿重复提取同类内容）"
REJECTED_NOTE = (
    "用户删除或降级过下面这些候选，它们对用户没有长期价值：不要重复提取同一类内容，"
    "也不要换个说法重提。这只是反例清单，不是用户现在的偏好。"
)


def preload(config: Config) -> None:
    """Import LiteLLM at startup when extraction is configured: the import takes seconds, too long for a tool call."""
    if config.extract_model:
        os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # no network fetch on import
        import litellm  # noqa: F401


def _memory_block(vault) -> str:
    lines, used = [], 0
    for text in entry_texts(vault):
        used += estimate_tokens(text) + 1
        if used > MEMORY_TOKENS:
            break
        lines.append(f"- {text}")
    return "\n".join(lines) or "（无）"


def _one_line(text: str) -> str:
    """A record's text as one bullet: an embedded newline would otherwise add lines to the prompt."""
    return " ".join(text.split())


def _rejected_block(vault) -> str:
    """The prompt section listing the candidates the user deleted or downgraded, or nothing.

    `ark/feedback.jsonl` is appended by the memory tools, so a missing file, an empty one, a corrupted
    line or a record without `before.text` is an ordinary state, not an error: each is skipped and
    extraction proceeds as if that record were not there. The newest records come first, each text
    once, within `REJECTED_ENTRIES` and `REJECTED_TOKENS`, so a long history cannot crowd out the
    excerpt it is supposed to steer.
    """
    try:
        lines = (vault / FEEDBACK_REL).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return ""
    texts: list[str] = []
    for line in reversed(lines):  # the log is append-only, so the last line is the newest record
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("action") not in REJECT_ACTIONS:
            continue
        before = row.get("before")
        text = before.get("text") if isinstance(before, dict) else None
        if isinstance(text, str) and text.strip():
            flat = _one_line(text)
            if flat and flat not in texts:
                texts.append(flat)
    kept: list[str] = []
    used = 0
    for text in texts[:REJECTED_ENTRIES]:
        cost = estimate_tokens(text) + 1  # the "- " prefix
        if used + cost > REJECTED_TOKENS:
            break
        kept.append(text)
        used += cost
    if not kept:
        return ""
    return f"{REJECTED_HEADING}\n{REJECTED_NOTE}\n" + "\n".join(f"- {text}" for text in kept) + "\n\n"


def _usage_path(config: Config):
    return config.vault / ".ark" / USAGE_FILE


def _used_today(config: Config) -> int:
    try:
        data = json.loads(_usage_path(config).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if not isinstance(data, dict) or data.get("date") != date.today().isoformat():
        return 0
    return data["tokens"] if isinstance(data.get("tokens"), int) else 0


def _add_usage(config: Config, tokens: int) -> None:
    path = _usage_path(config)
    path.parent.mkdir(exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps({"date": date.today().isoformat(), "tokens": _used_today(config) + tokens}),
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temp, path)


def _scrub(message: str) -> str:
    """Remove secrets from an error message before it goes into a tool result."""
    for name, value in os.environ.items():
        if len(value) >= 8 and any(word in name.upper() for word in ("KEY", "TOKEN", "SECRET", "PASSWORD")):
            message = message.replace(value, "***")
    return message


def _parse(content: str) -> list[dict[str, str | None]]:
    """The candidates in a model reply; raises ValueError when the reply is not the expected list."""
    text = content.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    try:
        items = json.loads(fenced.group(1) if fenced else text)
    except ValueError as e:
        raise ValueError("the reply is not JSON") from e
    if not isinstance(items, list):
        raise ValueError("the reply is not a JSON list")
    found: list[dict[str, str | None]] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("a candidate is not an object")
        text_, kind, quote = item.get("text"), item.get("kind"), item.get("quote")
        if not isinstance(text_, str) or not text_.strip() or not isinstance(kind, str) or not kind.strip():
            raise ValueError("a candidate has no text or kind")
        if quote is not None and not isinstance(quote, str):
            raise ValueError("a candidate's quote is not a string")
        found.append({"text": text_.strip(), "kind": kind.strip(), "quote": quote.strip() if quote else None})
    return found


def _skipped(reason: str) -> dict[str, Any]:
    return {"status": "skipped", "reason": reason}


def _failed(reason: str) -> dict[str, Any]:
    return {"status": "failed", "reason": _scrub(reason)}


@dataclass
class Call:
    """One completed model call, or why it did not happen."""

    text: str | None = None
    reason: str = ""
    failed: bool = False

    @property
    def ok(self) -> bool:
        return self.text is not None


def call_metered(config: Config, model: str | None, api_base: str | None, prompt: str) -> Call:
    """Make one model call charged to the daily extraction pool, or say why it did not run.

    Both LLM calls Ark makes for a checkpoint — memory extraction, and the agent host's thread
    organising — come through here, so a day's spending is one number in `.ark/extract-usage.json`
    and one `[budget.extract] daily_tokens` limit, rather than two pools that each look affordable.
    The whole thing is held under one lock from the check through the spend: two checkpoints at once
    take turns, and each sees what the previous one spent.
    """
    if not model:
        return Call(reason="no [model] extract is configured in ark.toml")
    if config.extract_daily_tokens is None:
        return Call(reason=NO_DAILY_LIMIT)
    with _USAGE_LOCK:
        used = _used_today(config)
        if used >= config.extract_daily_tokens:
            return Call(reason=f"the daily extraction budget is used up ({used} of {config.extract_daily_tokens} tokens)")
        try:
            import litellm

            response = litellm.completion(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                api_base=api_base,
                timeout=float(os.environ.get(TIMEOUT_ENV, TIMEOUT_SECONDS)),
                num_retries=0,
                temperature=0,
            )
        except Exception as e:
            return Call(reason=f"the model call failed: {type(e).__name__}: {_scrub(str(e))}", failed=True)
        usage = getattr(response, "usage", None)
        _add_usage(config, int(getattr(usage, "total_tokens", 0) or 0))
    try:
        return Call(text=response.choices[0].message.content or "")
    except (AttributeError, IndexError) as e:
        return Call(reason=f"the model returned no message: {type(e).__name__}", failed=True)


def extract(config: Config, thread: str, host: str, excerpt: str | None) -> dict[str, Any]:
    """Run one extraction for a checkpoint of `thread`; returns `{status, ids}` or `{status, reason}`."""
    if not excerpt or not excerpt.strip():
        return _skipped("no excerpt was given")
    prompt = PROMPT.format(
        memory=_memory_block(config.vault), rejected=_rejected_block(config.vault), excerpt=excerpt.strip()
    )
    call = call_metered(config, config.extract_model, config.extract_api_base, prompt)
    if not call.ok:
        return _failed(call.reason) if call.failed else _skipped(call.reason)
    try:
        # The shared `<think>` scrubber runs before the JSON is read, so a reasoning model's
        # inner monologue can never reach the candidates (LiteLLM usually lifts it into
        # `reasoning_content` first; this keeps the guarantee Ark's own).
        candidates = _parse(strip_think_blocks(call.text or ""))
    except ValueError as e:
        return _failed(f"the model's reply could not be used: {e}")
    return _write(config, thread, host, candidates, excerpt)


def _written(ids: list[str], dropped: int) -> dict[str, Any]:
    return {"status": "done", "ids": ids} | ({"dropped": dropped} if dropped else {})


def _write(config: Config, thread: str, host: str, candidates: list[dict[str, str | None]], excerpt: str) -> dict[str, Any]:
    """Write the usable candidates; `dropped` counts those with an unknown kind or a quote not in the excerpt."""
    valid = [c for c in candidates if c["kind"] in KINDS and (c["quote"] is None or c["quote"] in excerpt)]
    dropped = len(candidates) - len(valid)
    with WRITE_LOCK:
        known = {text.strip() for text in entry_texts(config.vault)}
        fresh = []
        for candidate in valid:
            if candidate["text"] not in known:
                known.add(candidate["text"])
                fresh.append(candidate)
        if not fresh:
            return _written([], dropped)
        entries: list[tuple[str, dict[str, str], str]] = []
        for candidate in fresh:
            memory_id = new_id(config.vault)
            while any(memory_id == taken for taken, _, _ in entries):
                memory_id = new_id(config.vault)
            now = _now()
            fields = {"id": memory_id, "kind": candidate["kind"] or "", "status": "inferred"}
            if candidate["quote"]:
                fields["quote"] = candidate["quote"]
            fields |= {"source": f"extract (thread {thread})", "host": host, "created": now, "updated": now}
            entries.append((memory_id, fields, candidate["text"] or ""))

        def apply() -> None:
            for memory_id, fields, text in entries:
                save_entry(config.vault, memory_id, fields, text)

        try:
            commit_paths(config, host, "extract", f"{len(entries)} memories", [_entry_rel(i) for i, _, _ in entries], apply)
        except Exception as e:
            return _failed(f"the entries could not be committed: {type(e).__name__}: {e}")
        return _written([i for i, _, _ in entries], dropped)
