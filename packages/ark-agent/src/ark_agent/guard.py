"""Same-turn loop guard: a repeated read, and a run of empty retrievals.

A model that already has a note's content sometimes asks for it again with the same arguments,
spending a whole step to learn nothing. The guard remembers, per turn, which read calls already
ran and what they returned, and answers an identical repeat with a correction that points at the
receipt the model still holds — without calling the tool a second time.

Two things keep the guard from suppressing evidence the model actually needs:

- a receipt is only reusable while it is still in the model's view. Once the projection has
  replaced it with a stub, re-reading is the correct move, so the repeat is allowed;
- a write that happened after the receipt may have changed what a read returns, so any successful
  write between the two calls makes the repeat legitimate as well.

A failed read is never reused either: a failure is not evidence about the vault.

Nothing here knows tool names. Whether a call is read-only, and therefore eligible at all, is
answered by the trusted contract (`ark_agent.confirmation.side_effect_of`); emptiness is read off
the receipt's own shape. The one exception is the agent's own two meta tools: they are declared
`read` because they touch no data, but each call answers *this* step, so reusing an earlier receipt
would hide a freshly mounted Skill or tool group.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from ark_core import contract

from .confirmation import LOCAL_TOOLS

#: How many empty retrievals in a row earn a hint about shortening or re-tagging the query.
DEFAULT_EMPTY_SEARCH_THRESHOLD = 3

#: The JSON fields a list-returning tool puts its hits in (`search`, `recall`, `search_memory`).
LIST_KEYS = ("results", "hits", "items", "data", "notes", "matches")

REUSE = (
    "第 {step} 步已经用完全相同的参数调用过 {tool}（参数：{arguments}），"
    "那份结果仍在你当前的工具回执里，这次没有重新执行（重复的只读调用会被短路）。直接使用已有的结果即可。"
    "如果确实需要新内容，请换一组参数或行段范围；内容可能已被写入改变时，先完成写入再读。"
)

EMPTY_HINT = (
    "连续 {count} 次检索都没有命中。与其继续用相近的说法重试，不如换一种做法："
    "把查询拆短（只留最核心的一两个词）、换用笔记里可能出现的标签或同义词、"
    "或者直接看目录与相邻笔记。如果资料确实不足，就如实说明没有找到依据，"
    "并说清还缺什么，不要用猜测填补。"
)


def call_key(tool: str, arguments: dict) -> str:
    """A call's identity: the tool plus its arguments, independent of key order and spacing."""
    return f"{tool}\x00{json.dumps(arguments or {}, ensure_ascii=False, sort_keys=True, separators=(',', ':'))}"


def is_empty_receipt(text: str) -> bool:
    """Whether a read receipt carries no result at all.

    Three shapes mean "nothing found": no text, an empty JSON array or object, or a payload whose
    only list is empty (`{"results": [], "truncated": false}`). Anything else counts as a result,
    because a receipt that names one thing is not a miss.
    """
    if not text or not text.strip():
        return True
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return False
    if isinstance(data, list):
        return not data
    if isinstance(data, dict):
        lists = [key for key in LIST_KEYS if isinstance(data.get(key), list)]
        if not lists:
            return not data
        if any(data[key] for key in lists):
            return False
        # The lists are empty: empty too are the scalars a "no hits" answer carries along.
        return all(
            value in (None, False, 0, "", [], {})
            for key, value in data.items()
            if key not in LIST_KEYS
        )
    return False


@dataclass(frozen=True)
class Attempt:
    """One read call of this turn, and what it left behind.

    `succeeded` is false for a failed or unknown outcome alike: neither is evidence about the
    vault, so neither may stand in for a later identical read.
    """

    call_id: str
    tool: str
    step: int
    succeeded: bool
    chars: int
    #: How many writes the turn had made when this receipt arrived.
    writes: int
    arguments: dict


@dataclass
class LoopGuard:
    """The calls this turn already made, and how many retrievals in a row came back empty."""

    empty_threshold: int = DEFAULT_EMPTY_SEARCH_THRESHOLD
    turn: int = -1
    _attempts: dict[str, Attempt] = field(default_factory=dict)
    _empty_run: int = 0
    _writes: int = 0

    def begin_turn(self, turn: int) -> None:
        """Start a fresh turn: a step in a new turn is not a loop."""
        if turn == self.turn:
            return
        self.turn = turn
        self._attempts.clear()
        self._empty_run = 0
        self._writes = 0

    @property
    def empty_run(self) -> int:
        """How many read calls in a row returned nothing."""
        return self._empty_run

    def reusable(
        self,
        tool: str,
        arguments: dict,
        *,
        step: int,
        side_effect: str,
        folded: set[str],
    ) -> Attempt | None:
        """The earlier identical call this one may reuse, or None when it must really run.

        Reuse needs all four: the same tool and arguments ran earlier in this turn, it succeeded,
        nothing was written since, and its receipt is still in the model's view rather than folded
        into a stub. Anything else means the evidence is gone or stale, and calling again is right.

        `ark_load_skill` and `ark_enable_toolset` are never reused: their answer describes the state
        of *this* step (what is mounted now), so replaying an older receipt would be answering a
        different question - and both are idempotent, so running them again costs nothing.
        """
        if side_effect != contract.READ or tool in LOCAL_TOOLS:
            return None
        attempt = self._attempts.get(call_key(tool, arguments))
        if attempt is None:
            return None
        if attempt.step >= step:  # the same batch cannot see its own results yet
            return None
        if not attempt.succeeded:  # a failed or unknown read is not evidence about the vault
            return None
        if attempt.writes != self._writes:  # a write since then may have changed the answer
            return None
        if attempt.call_id in folded:  # the model holds a stub, not the receipt
            return None
        return attempt

    def record(
        self,
        tool: str,
        arguments: dict,
        *,
        call_id: str,
        step: int,
        succeeded: bool,
        text: str,
        side_effect: str,
    ) -> None:
        """Remember one finished read call, and keep the empty-retrieval run current."""
        if side_effect != contract.READ:
            return
        self._attempts[call_key(tool, arguments)] = Attempt(
            call_id=call_id,
            tool=tool,
            step=step,
            succeeded=succeeded,
            chars=len(text or ""),
            writes=self._writes,
            arguments=dict(arguments or {}),
        )
        self._empty_run = self._empty_run + 1 if is_empty_receipt(text) else 0

    def note_write(self, success: bool) -> None:
        """A write that succeeded may have changed what a later read returns."""
        if success:
            self._writes += 1

    def empty_hint(self) -> str:
        """The guidance to append after enough retrievals in a row came back empty."""
        if self.empty_threshold <= 0 or self._empty_run < self.empty_threshold:
            return ""
        return EMPTY_HINT.format(count=self._empty_run)


def reuse_message(attempt: Attempt) -> str:
    """What the model is told instead of the tool running again."""
    arguments = json.dumps(attempt.arguments, ensure_ascii=False, sort_keys=True)
    return REUSE.format(step=attempt.step, tool=attempt.tool, arguments=arguments)
