"""The working plan: a checklist the model maintains itself while a long turn runs.

A task that spans many steps outruns the conversation: once the projection folds early tool
receipts, a checklist the model stated in prose is gone with them. `ark_plan` writes the
checklist into the system area's `working_plan` section, where folding cannot reach it, and
every update travels to the panel as an `ark.plan` event. The turn's exit paths clear the
section (`Agent._close`), so a finished task's plan never leaks into the next turn.

The rules are pure and know nothing about the agent: what a step must look like, the cap that
keeps the section a checklist rather than a transcript, and the one rendering. The agent wires
them into the system area, the SSE stream and the turn's end.
"""

from __future__ import annotations

#: How many steps one plan may hold. A checklist is a draft, not a transcript: past this the
#: model should split the task or fold steps together, and a silent truncation would rewrite
#: its plan without saying so.
MAX_STEPS = 20

STATUS_VALUES = ("pending", "in_progress", "done", "skipped")

_MARKERS = {"pending": "[ ]", "in_progress": "[~]", "done": "[x]", "skipped": "[-]"}


class PlanError(ValueError):
    """A plan the tool refused, with the rule the input violated."""


def _type_name(value) -> str:
    """The value's shape in JSON terms, for an error that names what arrived."""
    if value is None:
        return "缺失（null）"
    if isinstance(value, bool):
        return "布尔值"
    if isinstance(value, str):
        return "字符串"
    if isinstance(value, (int, float)):
        return "数字"
    if isinstance(value, dict):
        return "对象"
    if isinstance(value, list):
        return "列表"
    return type(value).__name__


def _step(raw, index: int) -> dict:
    """One validated step. The reason names the field, the index and the rule."""
    where = f"steps[{index}]"
    if not isinstance(raw, dict):
        raise PlanError(f"{where} 必须是步骤对象（含 title 与 status），收到的是{_type_name(raw)}。")
    title = raw.get("title")
    if title is None:
        raise PlanError(f"{where}.title 必须是非空字符串：每一步都要有标题。")
    if not isinstance(title, str):
        raise PlanError(f"{where}.title 必须是非空字符串，收到的是{_type_name(title)}。")
    title = title.strip()
    if not title:
        raise PlanError(f"{where}.title 必须是非空字符串，不能只有空白。")
    status = raw.get("status")
    if status is None:
        raise PlanError(f"{where}.status 必须是 {' / '.join(STATUS_VALUES)} 之一：每一步都要标明状态。")
    if status not in STATUS_VALUES:
        raise PlanError(
            f"{where}.status 必须是 {' / '.join(STATUS_VALUES)} 之一，收到的是 {status!r}。"
        )
    step = {"title": title, "status": status}
    anchor = raw.get("anchor")
    if anchor is not None:
        if not isinstance(anchor, str):
            raise PlanError(f"{where}.anchor 必须是字符串（可省略），收到的是{_type_name(anchor)}。")
        if anchor.strip():
            step["anchor"] = anchor.strip()
    return step


def normalize_steps(raw) -> list[dict]:
    """The steps the tool was given, validated; raises `PlanError` naming the violated rule.

    An empty list is valid: it is how the model clears the plan. Anything that is not a list
    of `{title, status, anchor?}` objects, more steps than the cap, or an unknown status is
    refused instead of being repaired silently - the model sees the rule and resubmits.
    """
    if raw is None:
        raise PlanError(
            "缺少 steps 参数：steps 必须是一个步骤列表（每项含 title 与 status，可选 anchor），"
            "空列表表示清空当前计划。"
        )
    if not isinstance(raw, list):
        raise PlanError(
            f"steps 必须是一个步骤列表（每项含 title 与 status，可选 anchor），"
            f"收到的是{_type_name(raw)}。"
        )
    if len(raw) > MAX_STEPS:
        raise PlanError(f"steps 最多 {MAX_STEPS} 项，收到的是 {len(raw)} 项：请合并相近步骤后再提交。")
    return [_step(item, index) for index, item in enumerate(raw)]


def render(steps: list[dict]) -> str:
    """The `working_plan` section body: one checkbox line per step, anchors kept.

    An empty plan renders nothing, so the section disappears from the system prompt instead
    of lingering as an empty heading.
    """
    if not steps:
        return ""
    lines = ["## 当前任务计划", ""]
    for step in steps:
        marker = _MARKERS.get(step["status"], "[ ]")
        anchor = f"（{step['anchor']}）" if step.get("anchor") else ""
        lines.append(f"- {marker} {step['title']}{anchor}")
    lines += ["", "（用 ark_plan 更新每步状态，需要时附上已读行号锚点；本轮结束自动清空，答复中不必复述清单。）"]
    return "\n".join(lines)
