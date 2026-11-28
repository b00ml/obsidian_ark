"""The working plan's own rules: what `ark_plan` accepts, and what the system area renders.

Pure logic, no model and no serve: the black-box behaviour through a real `ark serve` is in
`test_working_plan_serve.py`, and the agent wiring (system area, events, clearing) in the
in-process tests at the bottom.
"""

import json

import pytest

from ark_agent.plan import MAX_STEPS, STATUS_VALUES, PlanError, normalize_steps, render


def tool_call(name: str, call_id: str = "call_1", **arguments):
    """Scripted FakeModel reply with one OpenAI-shaped streaming tool call."""
    return {
        "tool_calls": [
            {
                "index": 0,
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
        ]
    }


def system_of(request) -> str:
    return "\n".join(m["content"] for m in request["messages"] if m["role"] == "system")


def steps(*items):
    return [{"title": title, "status": status, **({"anchor": anchor} if anchor else {})}
            for title, status, *rest in items for anchor in (rest[0] if rest else None)]


def test_an_empty_list_is_valid_and_means_clearing():
    assert normalize_steps([]) == []


def test_a_step_is_kept_with_its_title_status_and_optional_anchor():
    plan = normalize_steps([{"title": " 通读主笔记 ", "status": "in_progress",
                             "anchor": "笔记/主线.md 第 10-40 行"}])
    assert plan == [{"title": "通读主笔记", "status": "in_progress", "anchor": "笔记/主线.md 第 10-40 行"}]


def test_a_step_without_an_anchor_has_no_anchor_key():
    assert normalize_steps([{"title": "整理结论", "status": "pending"}]) == [
        {"title": "整理结论", "status": "pending"}]


def test_an_explicit_null_or_blank_anchor_is_the_same_as_no_anchor():
    plan = normalize_steps([
        {"title": "一", "status": "pending", "anchor": None},
        {"title": "二", "status": "pending", "anchor": "   "},
    ])
    assert all("anchor" not in step for step in plan)


def test_extra_keys_in_a_step_are_ignored():
    plan = normalize_steps([{"title": "一", "status": "done", "note": "the model may add fields"}])
    assert plan == [{"title": "一", "status": "done"}]


def test_missing_steps_parameter_is_refused_by_naming_the_rule():
    with pytest.raises(PlanError, match="steps"):
        normalize_steps(None)


def test_a_non_list_steps_value_is_refused_by_naming_the_rule():
    with pytest.raises(PlanError, match="steps"):
        normalize_steps({"title": "一", "status": "pending"})


def test_a_non_object_step_is_refused_with_its_index():
    with pytest.raises(PlanError, match=r"steps\[1\]"):
        normalize_steps([{"title": "一", "status": "pending"}, "第二步"])


def test_a_step_without_a_title_is_refused_by_naming_the_field():
    with pytest.raises(PlanError, match=r"steps\[0\]\.title"):
        normalize_steps([{"status": "pending"}])


def test_a_blank_title_is_refused():
    with pytest.raises(PlanError, match="title"):
        normalize_steps([{"title": "   ", "status": "pending"}])


def test_a_step_without_a_status_is_refused_by_naming_the_field():
    with pytest.raises(PlanError, match=r"steps\[0\]\.status"):
        normalize_steps([{"title": "一"}])


def test_an_unknown_status_is_refused_with_the_valid_values():
    with pytest.raises(PlanError, match="doing") as excinfo:
        normalize_steps([{"title": "一", "status": "doing"}])
    for value in STATUS_VALUES:
        assert value in str(excinfo.value)


def test_a_non_string_anchor_is_refused():
    with pytest.raises(PlanError, match=r"steps\[0\]\.anchor"):
        normalize_steps([{"title": "一", "status": "pending", "anchor": 12}])


def test_more_steps_than_the_cap_are_refused_not_silently_truncated():
    overflow = [{"title": f"第 {n} 步", "status": "pending"} for n in range(MAX_STEPS + 1)]
    with pytest.raises(PlanError, match="20"):
        normalize_steps(overflow)


def test_the_cap_itself_is_accepted():
    full = [{"title": f"第 {n} 步", "status": "pending"} for n in range(MAX_STEPS)]
    assert len(normalize_steps(full)) == MAX_STEPS


def test_the_rendered_section_starts_with_a_header_and_one_line_per_step():
    text = render([
        {"title": "检索相关笔记", "status": "done"},
        {"title": "通读主线笔记", "status": "in_progress", "anchor": "主线.md 第 10-40 行"},
        {"title": "写综述", "status": "pending"},
        {"title": "旧方案", "status": "skipped"},
    ])

    assert text.startswith("## 当前任务计划")
    lines = text.splitlines()
    assert "- [x] 检索相关笔记" in lines
    assert "- [~] 通读主线笔记（主线.md 第 10-40 行）" in lines
    assert "- [ ] 写综述" in lines
    assert "- [-] 旧方案" in lines


def test_an_empty_plan_renders_nothing_so_the_section_disappears():
    assert render([]) == ""


def test_the_rendered_section_tells_the_model_how_it_is_maintained():
    text = render([{"title": "一", "status": "pending"}])

    assert "ark_plan" in text
    assert "清空" in text or "自动清空" in text


def test_a_repeated_identical_plan_update_runs_again_instead_of_being_short_circuited():
    """`ark_plan` is exempt from the repeat-read short-circuit: each call answers *this* step.

    An identical earlier call is not evidence the current step's plan is already in place - the
    model may legitimately re-state the same list to mark progress, and the receipt must say the
    update landed, not that it was skipped.
    """
    from ark_agent.guard import LoopGuard
    from ark_core import contract

    arguments = {"steps": [{"title": "一", "status": "pending"}]}
    guard = LoopGuard(empty_threshold=3)
    guard.begin_turn(1)
    guard.record("ark_plan", arguments, call_id="c1", step=1, succeeded=True,
                 text="已更新当前任务计划", side_effect=contract.READ)

    assert guard.reusable("ark_plan", arguments, step=2, side_effect=contract.READ, folded=set()) is None


# --- the agent wiring, in process (a real loop, no serve) -------------------------------------


def make_agent(tmp_path, fake_model):
    """An agent wired to the fake model, the same seam `test_agent_loop.py` uses."""
    from ark_agent.agent import Agent
    from ark_core.config import load_config
    from ark_core.server import create_server

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "ark.toml").write_text(
        f"""
vault = "."

[model]
chat = "openai/fake"
chat_api_base = "{fake_model.api_base}"

[budget.agent]
session_tokens = 100000
daily_tokens = 100000
""",
        encoding="utf-8",
    )
    (vault / "note.md").write_text("# note\n\n内容。\n", encoding="utf-8")
    config = load_config(vault / "ark.toml")
    return Agent(config=config, session_id="plan-test", vault=vault,
                 core_server=create_server(config, recover=False))


async def run(agent, text="开始"):
    return [event async for event in agent.run_turn([{"role": "user", "content": text}])]


@pytest.mark.anyio
async def test_a_plan_update_lands_in_the_system_area_of_the_next_request(tmp_path, fake_model):
    agent = make_agent(tmp_path, fake_model)
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=[
            {"title": "读主线笔记", "status": "in_progress", "anchor": "note.md 第 1-3 行"},
            {"title": "写综述", "status": "pending"},
        ]),
        {"content": "收到。"},
    ]

    await run(agent)

    system = system_of(fake_model.requests[1])
    assert "## 当前任务计划" in system
    assert "- [~] 读主线笔记（note.md 第 1-3 行）" in system
    assert "- [ ] 写综述" in system
    assert system.index("Available Skills") < system.index("## 当前任务计划")  # after the Skill index


@pytest.mark.anyio
async def test_the_plan_event_precedes_the_receipt_and_carries_the_steps(tmp_path, fake_model):
    agent = make_agent(tmp_path, fake_model)
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=[{"title": "读笔记", "status": "done"}]),
        {"content": "收到。"},
    ]

    events = await run(agent)
    kinds = [event["type"] for event in events]

    plan_events = [event["data"] for event in events if event["type"] == "ark.plan"]
    assert plan_events == [{"steps": [{"title": "读笔记", "status": "done"}]}]
    assert kinds.index("ark.plan") < kinds.index("ark.tool_result")


@pytest.mark.anyio
async def test_the_receipt_is_a_short_confirmation_not_the_plan_text(tmp_path, fake_model):
    agent = make_agent(tmp_path, fake_model)
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=[
            {"title": f"第 {n} 步", "status": "pending"} for n in range(6)
        ]),
        {"content": "收到。"},
    ]

    events = await run(agent)
    result = next(event["data"]["result"] for event in events if event["type"] == "ark.tool_result")

    assert "已更新当前任务计划" in result
    assert "6 步" in result
    assert "## 当前任务计划" not in result  # the plan lives in the system area, not the history
    assert "第 5 步" not in result


@pytest.mark.anyio
async def test_an_empty_steps_list_clears_the_plan(tmp_path, fake_model):
    agent = make_agent(tmp_path, fake_model)
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=[{"title": "读笔记", "status": "pending"}]),
        tool_call("ark_plan", call_id="c2", steps=[]),
        {"content": "收到。"},
    ]

    events = await run(agent)

    assert "## 当前任务计划" not in system_of(fake_model.requests[2])
    plan_events = [event["data"] for event in events if event["type"] == "ark.plan"]
    assert plan_events == [
        {"steps": [{"title": "读笔记", "status": "pending"}]},
        {"steps": []},
    ]
    results = [event["data"]["result"] for event in events if event["type"] == "ark.tool_result"]
    assert "已清空当前任务计划" in results[1]


@pytest.mark.anyio
async def test_an_invalid_plan_is_refused_with_the_rule_and_the_turn_continues(tmp_path, fake_model):
    agent = make_agent(tmp_path, fake_model)
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=[{"title": "读笔记", "status": "doing"}]),
        tool_call("ark_plan", call_id="c2", steps=[{"title": "读笔记", "status": "in_progress"}]),
        {"content": "收到。"},
    ]

    events = await run(agent)
    results = [event["data"] for event in events if event["type"] == "ark.tool_result"]

    assert results[0]["state"] == "failed"
    assert "status" in results[0]["result"] and "doing" in results[0]["result"]
    assert results[1]["state"] == "ok"
    plan_events = [event["data"] for event in events if event["type"] == "ark.plan"]
    assert [e["steps"] for e in plan_events] == [[{"title": "读笔记", "status": "in_progress"}]]
    assert "- [~] 读笔记" in system_of(fake_model.requests[2])


@pytest.mark.anyio
async def test_a_repeated_identical_plan_update_runs_again_not_short_circuited(tmp_path, fake_model):
    agent = make_agent(tmp_path, fake_model)
    same = [{"title": "读笔记", "status": "pending"}]
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=same),
        tool_call("ark_plan", call_id="c2", steps=same),
        {"content": "收到。"},
    ]

    events = await run(agent)
    results = [event["data"] for event in events if event["type"] == "ark.tool_result"]

    assert all(result["state"] == "ok" for result in results)
    assert all("已更新当前任务计划" in result["result"] for result in results)
    assert not any("短路" in result["result"] for result in results)
    assert len([event for event in events if event["type"] == "ark.plan"]) == 2


@pytest.mark.anyio
async def test_the_plan_is_gone_from_the_next_turn_after_a_normal_end(tmp_path, fake_model):
    agent = make_agent(tmp_path, fake_model)
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=[{"title": "读笔记", "status": "pending"}]),
        {"content": "第一轮完成。"},
    ]
    await run(agent)

    fake_model.script = [{"content": "第二轮直接回答。"}]
    await run(agent, "换个问题")

    assert "## 当前任务计划" not in system_of(fake_model.requests[2])


@pytest.mark.anyio
async def test_a_turn_that_errored_also_clears_the_plan(tmp_path, fake_model):
    """An error after the plan was set still ends the turn: the next one starts clean.

    The crash stays permanent because litellm retries a dropped request transparently: every
    retry must crash too, or a scripted fallback would quietly answer and end the turn
    normally instead of through the error path.
    """
    agent = make_agent(tmp_path, fake_model)

    def crash(body):
        raise RuntimeError("fake model broke mid-turn")

    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=[{"title": "读笔记", "status": "pending"}]),
        crash,
        crash,
        crash,
        crash,
        crash,
    ]
    events = await run(agent)
    assert "ark.error" in [event["type"] for event in events]
    assert agent.system.get("working_plan") == ""

    fake_model.script = [{"content": "重新回答。"}]
    await run(agent, "换个问题")
    assert "## 当前任务计划" not in system_of(fake_model.requests[-1])


@pytest.mark.anyio
async def test_a_turn_cancelled_mid_stream_clears_the_plan(tmp_path, fake_model):
    """The panel closed the stream: the turn's reader is gone, and so is its plan."""
    agent = make_agent(tmp_path, fake_model)
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=[{"title": "读笔记", "status": "pending"}]),
        {"content": "第一轮完成。"},
    ]
    agen = agent.run_turn([{"role": "user", "content": "开始"}])
    while True:
        event = await agen.__anext__()
        if event["type"] == "ark.tool_result":
            break
    assert "## 当前任务计划" in agent.system.get("working_plan")

    await agen.aclose()

    assert agent.system.get("working_plan") == ""


@pytest.mark.anyio
async def test_the_wrap_up_request_still_carries_the_plan_and_the_next_turn_starts_clean(
    tmp_path, fake_model
):
    """Out of steps: the graceful wrap-up reads the plan; the turn after starts without it."""
    agent = make_agent(tmp_path, fake_model)
    agent.max_steps = 1
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=[{"title": "读笔记", "status": "pending"}]),
        {"content": "收尾答复。"},
    ]

    await run(agent)

    wrap_up = fake_model.requests[1]
    wrap_up_prompt = "\n".join(
        m["content"] for m in wrap_up["messages"] if m["role"] == "user"
    )
    assert "步数已经用完了" in wrap_up_prompt
    assert "## 当前任务计划" in system_of(wrap_up)

    fake_model.script = [{"content": "第二轮直接回答。"}]
    await run(agent, "换个问题")
    assert "## 当前任务计划" not in system_of(fake_model.requests[-1])


@pytest.mark.anyio
async def test_a_plan_call_keeps_its_step_serial_instead_of_joining_a_parallel_batch(
    tmp_path, fake_model
):
    """A step holding `ark_plan` is never dispatched as a concurrent batch.

    Pure rule check on the batch decision itself (the serve-level behaviour of the two meta tools
    is covered in `test_toolsets_serve.py`): two `ark_plan` calls are trusted reads that need no
    confirmation, so only the local-tool rule keeps the step strictly ordered.
    """
    from ark_agent.agent import TurnState

    agent = make_agent(tmp_path, fake_model)
    state = TurnState(turn_id="t", op_id="o", summary="s", conversation=[], totals={"input": 0, "output": 0, "error": None})
    state.queue = [
        {"id": "c1", "type": "function", "function": {"name": "ark_plan", "arguments": '{"steps": []}'}},
        {"id": "c2", "type": "function", "function": {"name": "ark_plan", "arguments": '{"steps": []}'}},
    ]

    assert agent._parallel_batch(state) is None
