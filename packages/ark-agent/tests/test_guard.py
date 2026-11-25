"""The loop guard's own rules, as a pure function of what a turn has already run.

The guard is deliberately small and knows no tool names: whether a call may be reused is decided
from the trusted side effect, the step the earlier receipt came from, whether it succeeded, whether
anything was written since, and whether the projection has folded it away. Those five facts are
the whole rule, so they are tested here directly; the end-to-end behaviour lives in
`test_parallel_guard_serve.py`.
"""

import json

from ark_agent.guard import LoopGuard, is_empty_receipt, reuse_message
from ark_core import contract

READ = contract.READ


def fresh(threshold: int = 3) -> LoopGuard:
    guard = LoopGuard(empty_threshold=threshold)
    guard.begin_turn(1)
    return guard


def record(guard, *, tool="mcp__ark-core__read", arguments=None, call_id="c1", step=1, succeeded=True,
           text="hit", side_effect=READ):
    guard.record(
        tool,
        arguments if arguments is not None else {"path": "a.md"},
        call_id=call_id,
        step=step,
        succeeded=succeeded,
        text=text,
        side_effect=side_effect,
    )


def test_an_identical_read_reuses_its_receipt() -> None:
    guard = fresh()
    record(guard)

    attempt = guard.reusable("mcp__ark-core__read", {"path": "a.md"}, step=2, side_effect=READ, folded=set())

    assert attempt is not None
    assert attempt.call_id == "c1" and attempt.step == 1
    assert "a.md" in reuse_message(attempt)


def test_argument_order_does_not_make_a_different_call() -> None:
    guard = fresh()
    record(guard, arguments={"path": "a.md", "range": [1, 5]})

    same = guard.reusable(
        "mcp__ark-core__read", {"range": [1, 5], "path": "a.md"}, step=2, side_effect=READ, folded=set()
    )

    assert same is not None


def test_a_different_argument_is_a_different_call() -> None:
    guard = fresh()
    record(guard)

    assert guard.reusable("mcp__ark-core__read", {"path": "b.md"}, step=2, side_effect=READ, folded=set()) is None
    assert guard.reusable("mcp__ark-core__search", {"path": "a.md"}, step=2, side_effect=READ, folded=set()) is None


def test_a_failed_or_folded_receipt_may_be_read_again() -> None:
    """A failure is not evidence, and a stub is not the body: both allow an identical re-read."""
    failed = fresh()
    record(failed, succeeded=False)
    assert failed.reusable("mcp__ark-core__read", {"path": "a.md"}, step=2, side_effect=READ, folded=set()) is None

    folded = fresh()
    record(folded)
    assert folded.reusable(
        "mcp__ark-core__read", {"path": "a.md"}, step=2, side_effect=READ, folded={"c1"}
    ) is None


def test_a_write_since_the_receipt_lets_the_read_run_again() -> None:
    guard = fresh()
    record(guard)
    guard.note_write(True)

    assert guard.reusable("mcp__ark-core__read", {"path": "a.md"}, step=2, side_effect=READ, folded=set()) is None

    # A failed write does not: nothing changed, so the receipt still holds.
    unchanged = fresh()
    record(unchanged)
    unchanged.note_write(False)
    assert unchanged.reusable(
        "mcp__ark-core__read", {"path": "a.md"}, step=2, side_effect=READ, folded=set()
    ) is not None


def test_only_trusted_reads_are_guarded() -> None:
    """A write is never "reused", and the rule comes from the contract, not from the tool's name."""
    guard = fresh()
    record(guard, tool="mcp__ark-core__read", side_effect=READ)

    for side_effect in (contract.VAULT_WRITE, contract.EXTERNAL_WRITE):
        assert guard.reusable(
            "mcp__ark-core__read", {"path": "a.md"}, step=2, side_effect=side_effect, folded=set()
        ) is None


def test_a_new_turn_starts_over() -> None:
    guard = fresh()
    record(guard)
    guard.begin_turn(2)

    assert guard.reusable("mcp__ark-core__read", {"path": "a.md"}, step=1, side_effect=READ, folded=set()) is None
    assert guard.empty_run == 0


def test_a_receipt_from_the_same_step_cannot_be_reused() -> None:
    """Within one batch the earlier result is not in the model's view yet."""
    guard = fresh()
    record(guard, step=3)

    assert guard.reusable("mcp__ark-core__read", {"path": "a.md"}, step=3, side_effect=READ, folded=set()) is None


def test_the_empty_run_counts_consecutive_misses_and_resets_on_a_hit() -> None:
    guard = fresh(threshold=2)
    record(guard, call_id="c1", text=json.dumps([]))
    assert guard.empty_run == 1 and guard.empty_hint() == ""

    record(guard, call_id="c2", arguments={"q": "另一"}, text=json.dumps({"results": [], "truncated": False}))
    assert guard.empty_run == 2
    assert "拆短" in guard.empty_hint()

    record(guard, call_id="c3", arguments={"q": "命中"}, text=json.dumps([{"path": "a.md"}]))
    assert guard.empty_run == 0 and guard.empty_hint() == ""


def test_a_receipt_with_any_result_is_not_empty() -> None:
    assert is_empty_receipt("")
    assert is_empty_receipt("   ")
    assert is_empty_receipt("[]")
    assert is_empty_receipt("{}")
    assert is_empty_receipt(json.dumps({"results": [], "truncated": False}))
    assert not is_empty_receipt(json.dumps([{"path": "a.md"}]))
    assert not is_empty_receipt(json.dumps({"results": [{"path": "a.md"}], "truncated": False}))
    assert not is_empty_receipt("不是 JSON 的普通文本")


def test_the_hint_can_be_switched_off() -> None:
    guard = fresh(threshold=0)
    for index in range(5):
        record(guard, call_id=f"c{index}", text="[]")

    assert guard.empty_run == 5
    assert guard.empty_hint() == ""
