"""What a session end sends to `checkpoint`, and what it is allowed to believe back.

Two boundaries, both strict on purpose.

**What the model is shown.** `tidy_input` builds the organising input from the session's own
messages: the user's own words, the assistant's closing answer of each turn, the paths this session
wrote, and the thread's saved sections as a baseline. Tool results are deliberately absent — a
checkpoint never needs the body of a `read`, and passing the whole conversation is what made this
call expensive and, in a long session, longer than the model's context.

**What counts as an answer.** `parse_organised` accepts only the five sections the Core contract
publishes (`ark_core.threads.SECTIONS`) and nothing else; `parse_receipt` accepts a save only when
Core itself said `saved` or `pending`, and keeps the memory extraction as the separate result it is.
A reply that says nothing usable is an error, never a defaulted "saved": the promise that another
host can pick this thread up depends on that distinction.

The model call is not made here. `ark_core.extract.call_metered` makes it, so an organising call
and a memory extraction are charged to one daily pool instead of two silent ones.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ark_core.thinking import strip_think_blocks

SECTIONS = ("当前假设", "未决问题", "待定决策", "下一步", "已确认")
THREAD = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
# A session's own history can be long; only its shape matters here, not its length.
MAX_ITEMS = 40
MAX_ITEM_CHARS = 1500
# Tool arguments that name a place in the vault, under the names Core's write tools use.
PATH_KEYS = ("path", "file", "note", "target", "src", "from", "dst", "to")
MISSING_EXTRACTION = "the checkpoint reply carried no memory extraction result"
ORGANISING_PROMPT = """你是话题线程的整理助手。下面是一次会话结束时的整理输入：用户自己的原话、\
助手每轮的定稿结论、本轮写入的路径摘要，以及该线程已保存的断点基线。

把它整理成对这个话题有用的思考断点。规则：
- 五个段落，键名只能是 当前假设、未决问题、待定决策、下一步、已确认；
- 只写有变化的段落，没变化就省略这个键；每段是简短的 Markdown 列表；
- 写这个话题的进展，不是对话记录：不要复述寒暄，不要写谁说了什么；
- 已有断点里已经正确的内容要保留，除非这次会话明确推翻了它；
- thread 填这个话题的线程名（小写字母、数字、- 和 _，至多 64 字符）；\
已有断点里给了 thread 就用它，不要另起新名；
- title 只在新话题时给一个简短标题。

只输出严格的 JSON，不要解释或 Markdown 围栏：
{"thread": "<线程名>", "title": "<新话题的标题，可省略>", "state_patch": {"下一步": "- ..."}}

## 整理输入
__INPUT__
"""


def organising_prompt(data: dict[str, Any]) -> str:
    """The organising prompt for one session; the input is substituted, never format-formatted.

    `str.format` would read the JSON example above as fields — a `KeyError` at the first session
    end — so the one placeholder is a literal token replaced here.
    """
    return ORGANISING_PROMPT.replace("__INPUT__", json.dumps(data, ensure_ascii=False, indent=2))


class OrganiseError(Exception):
    """The model's reply cannot be used as an organising answer; the message says why."""


@dataclass
class OrganiseSkipped:
    """Why this session's end was not organised at all: nothing was saved, and the reason says why."""

    reason: str
    status: Literal["skipped"] = "skipped"


@dataclass
class Organised:
    """A usable organising answer: the thread to save to, and the sections that changed."""

    thread: str
    state_patch: dict[str, str]
    excerpt: str
    title: str | None = None
    thread_given: bool = False  # the model named the thread itself, so a new one may get a title


class StatePatch(BaseModel):
    """The sections a checkpoint may change. A section left out is one that did not change."""

    model_config = ConfigDict(extra="forbid")

    当前假设: str | None = None
    未决问题: str | None = None
    待定决策: str | None = None
    下一步: str | None = None
    已确认: str | None = None

    def changes(self) -> dict[str, str]:
        """The sections that were given and are not blank, in the design's order."""
        return {name: text.strip() for name, text in self.model_dump().items() if text and text.strip()}


class OrganisedReply(BaseModel):
    """One usable organising answer as the model shaped it."""

    model_config = ConfigDict(extra="forbid")

    thread: str | None = None
    title: str | None = None
    state_patch: StatePatch = Field(default_factory=StatePatch)

    @field_validator("thread")
    @classmethod
    def _a_thread_name(cls, value: str | None) -> str | None:
        if value is None or value.strip() == "":
            return None
        value = value.strip()
        if not THREAD.fullmatch(value):
            raise ValueError(
                f"thread must match a-z, 0-9, '-' and '_', start with a letter or digit and be at most "
                f"64 characters, got {value!r}"
            )
        return value

    @field_validator("title")
    @classmethod
    def _one_line_title(cls, value: str | None) -> str | None:
        if value is None or value.strip() == "":
            return None
        value = value.strip()
        if "\n" in value or "\r" in value:
            raise ValueError("title must be a single line")
        return value

    def is_empty(self) -> bool:
        """True when the reply carries nothing Core could save."""
        return not self.thread and not self.title and not self.state_patch.changes()


class Extraction(BaseModel):
    """Core's memory extraction outcome: a result of its own, never part of the save."""

    status: Literal["done", "skipped", "failed"] = "skipped"
    ids: list[str] = Field(default_factory=list)
    reason: str = ""

    def reported(self) -> dict[str, Any]:
        """The shape Core itself reports, so the panel sees one contract from either side."""
        return {"status": self.status} | ({"ids": self.ids} if self.ids else {}) | (
            {"reason": self.reason} if self.reason else {}
        )


class Receipt(BaseModel):
    """The committed part of Core's `checkpoint` reply, as far as the agent may believe it."""

    model_config = ConfigDict(extra="ignore")

    thread: str
    status: Literal["saved", "pending"]
    rev: str = ""
    pending_id: str | None = None
    commit: str | None = None
    message: str = ""
    extraction: Extraction = Field(
        default_factory=lambda: Extraction(status="skipped", reason=MISSING_EXTRACTION)
    )


def clean(text: Any) -> str:
    """One user or assistant message as a single flattened line."""
    if not isinstance(text, str):
        return ""
    return " ".join(text.split())


def _clip(text: str) -> str:
    return text if len(text) <= MAX_ITEM_CHARS else f"{text[:MAX_ITEM_CHARS]}…"


def user_words(messages: list[dict]) -> list[str]:
    """What the user themselves said, cleaned, oldest first."""
    return [clean(m.get("content")) for m in messages if m.get("role") == "user" and clean(m.get("content"))]


def conclusions(messages: list[dict]) -> list[str]:
    """The assistant's closing answer of each turn: its last non-empty text before the next user word.

    A turn's earlier assistant texts are the drafts it thought out loud while calling tools; the
    last one is what it settled on, which is what a checkpoint should record.
    """
    found: list[str] = []
    pending = ""
    for message in messages:
        role = message.get("role")
        if role == "user":
            if pending:
                found.append(pending)
                pending = ""
            continue
        if role == "assistant":
            text = clean(message.get("content"))
            if text:
                pending = text
    if pending:
        found.append(pending)
    return found


def written_paths(arguments: dict) -> list[str]:
    """The vault paths a write call named, in the argument order Core's tools use."""
    if not isinstance(arguments, dict):
        return []
    found = []
    for key in PATH_KEYS:
        value = arguments.get(key)
        if isinstance(value, str) and value.strip():
            found.append(value.strip())
    return found


def tidy_input(messages: list[dict], standing: Any, written: list[str]) -> dict[str, Any]:
    """The organising input: cleaned words, the turns' conclusions, write paths and the baseline.

    `standing` is the session's `ark_agent.standing.Standing` (or None when no `resume` ran). Its
    saved sections are the baseline the model must build on rather than re-invent.
    """
    baseline: dict[str, Any] = {}
    if standing is not None and getattr(standing, "thread", None):
        baseline = {
            "thread": standing.thread,
            "title": standing.title,
            "state": {name: text.strip() for name, text in (standing.state or {}).items() if text and text.strip()},
        }
    return {
        "用户原话": [_clip(text) for text in user_words(messages)][-MAX_ITEMS:],
        "助手结论": [_clip(text) for text in conclusions(messages)][-MAX_ITEMS:],
        "本轮写入路径": list(dict.fromkeys(written)),
        "已有断点": baseline,
    }


def organising_target(config: Any) -> tuple[str | None, str | None, bool]:
    """(model, api_base, paid by the extraction pool) for one organising call.

    The extraction pool is the pair (`[model] extract`, `[budget.extract] daily_tokens`): with both
    configured, organising runs on the extraction model and its spend lands in the same day's count
    as memory extraction, so one session end is one number rather than two pools that each look
    affordable. With either half missing there is no extraction side to charge, so the conversation
    model organises and the agent's own budget pays — a checkpoint must not be refused because the
    vault was never set up for extraction.
    """
    pooled = bool(getattr(config, "extract_model", None)) and getattr(config, "extract_daily_tokens", None) is not None
    if pooled:
        return config.extract_model, config.extract_api_base, True
    return config.chat_model, config.chat_api_base, False


def excerpt_of(messages: list[dict], limit: int = 2000) -> str:
    """The user's own words, as the one-shot input of memory extraction; never stored."""
    text = "\n\n".join(user_words(messages))
    return text if len(text) <= limit else f"{text[:limit]}..."


def _describe(error: ValidationError) -> str:
    parts = []
    for item in error.errors():
        where = ".".join(str(part) for part in item["loc"]) or "the reply"
        parts.append(f"{where}: {item['msg']}")
    return f"{'; '.join(parts)} — the sections are {', '.join(SECTIONS)}"


def _json_object(text: str, what: str) -> dict[str, Any]:
    stripped = (text or "").strip()
    if stripped == "":
        raise OrganiseError(f"{what} is empty")
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", stripped, re.DOTALL)
    try:
        payload = json.loads(fenced.group(1) if fenced else stripped)
    except ValueError:
        raise OrganiseError(f"{what} is not JSON") from None
    if not isinstance(payload, dict):
        raise OrganiseError(f"{what} is not a JSON object")
    return payload


def parse_organised(text: str) -> OrganisedReply:
    """One organising reply, validated: five sections only, a real thread name, something to save.

    A reasoning model's `<think>` blocks are stripped before the JSON is read, so the monologue
    is never mistaken for a section (and never saved into a thread).
    """
    payload = _json_object(strip_think_blocks(text), "the organising reply")
    try:
        organised = OrganisedReply.model_validate(payload)
    except ValidationError as error:
        raise OrganiseError(_describe(error)) from None
    if organised.is_empty():
        raise OrganiseError("the reply has nothing to save: no thread, no title and no changed section")
    return organised


def parse_receipt(text: str) -> dict[str, Any]:
    """Core's `checkpoint` receipt, validated: a save is only what Core called a save.

    A plain dict, because this is what the panel is told: the two independent results and the ids
    it needs to continue, and nothing the model could have made up.
    """
    payload = _json_object(text, "the checkpoint reply")
    try:
        receipt = Receipt.model_validate(payload)
    except ValidationError as error:
        raise OrganiseError(_describe(error)) from None
    return {**receipt.model_dump(mode="json"), "extraction": receipt.extraction.reported()}
