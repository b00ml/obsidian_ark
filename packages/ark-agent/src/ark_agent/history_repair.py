"""Tool-history pairing self-repair: the conversation a model request carries is always legal.

A turn that was cancelled mid-tool-batch, hit an exception, or lost its stream can leave the
buffer with an `assistant.tool_calls` message whose receipts never arrived, or a `role: tool`
message whose call is nowhere in the history. Either one makes the next model request a
protocol violation and the upstream answers HTTP 400 — the session is stuck, not just wrong.

This module is the deterministic fix, run before every model projection (and after a
cancelled turn is settled back into the buffer):

- each `assistant` message owns the contiguous run of `role: tool` messages immediately
  following it. A call id answered there stays untouched;
- a call id with no receipt gets one, and a repaired block is re-emitted in the original
  `tool_calls` order. The inserted receipt is a deterministic interruption notice: a write
  may or may not have taken effect and must never be replayed blind, a read changed nothing
  and can be repeated;
- a `role: tool` message with no call asking for it (orphan), or one already answered
  (duplicate), is dropped — wherever in the history it sits;
- a history that is already fully paired comes back as the same object, byte for byte —
  the repair is idempotent by construction, so running it every step costs a scan and
  changes nothing.

The repair never invents results: an inserted receipt says the call was interrupted, never
what it would have returned.
"""

from __future__ import annotations

from typing import Callable

# The side-effect categories a receipt's wording depends on (`ark_core.contract` names them).
READ = "read"
VAULT_WRITE = "vault_write"
EXTERNAL_WRITE = "external_write"

_INTERRUPTION = {
    READ: "工具 {tool} 的调用因会话中断未收到回执。它是只读调用，没有产生任何写入；"
    "需要其结果时请按原参数重新调用。",
    VAULT_WRITE: "工具 {tool} 的调用因会话中断未收到回执，结果未知：这次写入可能已生效，"
    "也可能没有发生，不得假设它已生效，也不得自动重放。"
    "请先核实相关文件的真实内容，再决定下一步。",
    EXTERNAL_WRITE: "工具 {tool} 的调用因会话中断未收到回执，结果未知：该外部动作可能已在"
    "目标系统生效，也可能没有。请先请用户到目标系统人工核实，再决定是否重新发起。",
}
_UNKNOWN_INTERRUPTION = (
    "工具 {tool} 的调用因会话中断未收到回执，结果未知：不得假设它已生效或失败。"
    "需要结果时请重新调用；若它可能改动了数据，先核实真实状态。"
)


def interruption_receipt(tool_name: str, side_effect: str | None) -> str:
    """The deterministic notice an unanswered call leaves behind, worded by its side effect."""
    template = _INTERRUPTION.get(side_effect) if side_effect else None
    return "[中断回执] " + (template or _UNKNOWN_INTERRUPTION).format(tool=tool_name)


def _missing_receipt(call: dict, side_effect_of: Callable[[str], str | None] | None) -> dict:
    name = (call.get("function") or {}).get("name") or ""
    side_effect = side_effect_of(name) if side_effect_of is not None else None
    return {"role": "tool", "tool_call_id": call.get("id"), "content": interruption_receipt(name, side_effect)}


def repair(messages: list[dict], side_effect_of: Callable[[str], str | None] | None = None) -> list[dict]:
    """The history with every `assistant.tool_calls` strictly paired, orphans and duplicates gone.

    Returns the same list object when the history is already fully paired; otherwise a new
    list, with every repaired block re-emitted in the original `tool_calls` order.
    `side_effect_of(tool_name)` may name the tool's declared side effect so an inserted
    receipt can say "write, verify first" vs "read, just call again"; without it the wording
    is the conservative unknown-effect one.
    """
    out: list[dict] = []
    changed = False
    index, count = 0, len(messages)
    while index < count:
        message = messages[index]
        out.append(message)
        index += 1
        calls = message.get("tool_calls") or [] if message.get("role") == "assistant" else []
        usable = [call for call in calls if call.get("id")]
        if not calls:
            # No open block here: any tool message the history parks next to a plain message
            # (or before the first assistant) is an orphan nobody asked for.
            while index < count and messages[index].get("role") == "tool":
                changed = True
                index += 1
            continue
        answered: dict[str, dict] = {}
        stray = 0
        while index < count and messages[index].get("role") == "tool":
            receipt = messages[index]
            call_id = receipt.get("tool_call_id")
            if call_id in answered or call_id not in {call["id"] for call in usable}:
                stray += 1  # a duplicate receipt, or one for a call that does not exist
            else:
                answered[call_id] = receipt
            index += 1
        if stray or len(answered) < len(usable):
            changed = True
            # The block needs repair: re-emit it whole, in tool_calls order, with the
            # deterministic interruption receipt standing in for every unanswered call.
            out.extend(answered.get(call["id"]) or _missing_receipt(call, side_effect_of) for call in usable)
        else:
            out.extend(messages[index - len(usable) : index])  # the block is fine: keep it verbatim
    if not changed:
        return messages
    return out
