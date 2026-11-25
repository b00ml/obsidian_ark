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
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

SECTIONS = ("当前假设", "未决问题", "待定决策", "下一步", "已确认")
THREAD = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
# A session's own history can be long; only its shape matters here, not its length.
MAX_ITEMS = 40
MAX_ITEM_CHARS = 1500
# Tool arguments that name a place in the vault, under the names Core's write tools use.
PATH_KEYS = ("path", "file", "note", "target", "src", "from", "dst", "to")
MISSING_EXTRACTION = "the checkpoint reply carried no memory extraction result"


class OrganiseError(Exception):
    """The model's reply cannot be used as an organising answer; the message says why."""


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


class Organised(BaseModel):
    """One usable organising answer: which thread, what to call it, and which sections changed."""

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


def parse_organised(text: str) -> Organised:
    """One organising reply, validated: five sections only, a real thread name, something to save."""
    payload = _json_object(text, "the organising reply")
    try:
        organised = Organised.model_validate(payload)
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
