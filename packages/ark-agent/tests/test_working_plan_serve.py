"""The working plan through a real `ark serve` + FakeModel: the black-box contract.

Every observation is public: the SSE stream the client saw, the system messages the model
received on each request, and the receipts the tool messages carried. Nothing here reads an
agent attribute; the pure rules and the in-process wiring live in `test_working_plan.py`.
"""

from test_confirmation import CORE_TOML, ENV, chat, events, tool_call, tool_calls

#: Folds every receipt older than the previous step, so the projection cannot be accused of
#: carrying the plan by accident: the plan lives in the system area, not in a receipt.
FOLD = '\n[agent]\nkeep_recent_steps = 1\nfold_char_threshold = 10\n'


def run_turn(server, text, session_id="plan-chat"):
    """One streaming chat turn; returns the (event, data) pairs it emitted."""
    client, response = chat(server, text=text, session_id=session_id)
    with client, response as stream:
        assert stream.status_code == 200
        return list(events(stream))


def system_prompt(request) -> str:
    return "\n".join(m["content"] for m in request["messages"] if m["role"] == "system")


def plan_events(seen) -> list[dict]:
    return [data for event, data in seen if event == "ark.plan"]


def tool_results(seen) -> list[dict]:
    return [data for event, data in seen if event == "ark.tool_result"]


def plan_steps(n):
    return [{"title": f"第 {i} 步：查证资料", "status": "in_progress" if i == 1 else "pending"}
            for i in range(1, n + 1)]


def test_a_plan_update_reaches_the_system_area_the_panel_and_a_short_receipt(
    start_serve, fake_model, save_manifest
):
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=plan_steps(3)),
        tool_call("mcp__ark-core__read", call_id="c2", path="note.md"),
        {"content": "看完了。"},
    ]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base) + FOLD, env=ENV)

    seen = run_turn(server, "跨多篇笔记整理一个主题")
    results = tool_results(seen)
    second = fake_model.requests[1]
    system = system_prompt(second)

    assert "## 当前任务计划" in system
    assert "- [~] 第 1 步：查证资料" in system
    assert "- [ ] 第 3 步：查证资料" in system
    assert plan_events(seen) == [{"steps": plan_steps(3)}]
    assert "已更新当前任务计划" in results[0]["result"]
    assert "第 3 步" not in results[0]["result"]  # a receipt, not a second copy of the plan
    assert [d for e, d in seen if e == "ark.pending_action"] == []  # no confirmation card

    assert save_manifest({
        "plan_in_system_area": "## 当前任务计划" in system,
        "step_statuses_rendered": "- [~] 第 1 步：查证资料" in system,
        "panel_event_steps": plan_events(seen)[0]["steps"],
        "receipt_names_update": "已更新当前任务计划" in results[0]["result"],
        "no_confirmation_card": [d for e, d in seen if e == "ark.pending_action"] == [],
    }) == {
        "plan_in_system_area": True,
        "step_statuses_rendered": True,
        "panel_event_steps": plan_steps(3),
        "receipt_names_update": True,
        "no_confirmation_card": True,
    }


def test_the_plan_survives_history_folding_across_steps(start_serve, fake_model, save_manifest):
    """Old receipts - the plan update's own receipt included - fold into stubs; the plan does not."""
    long_note = "# note\n\n" + "\n".join(f"第 {i} 行的内容，足够长以触发折叠阈值。" for i in range(60))
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=plan_steps(2)),                      # step 1
        tool_call("mcp__ark-core__read", call_id="c2", path="note.md"),                # step 2
        tool_call("mcp__ark-core__read", call_id="c3", path="note.md", range=[3, 20]),  # step 3
        tool_call("mcp__ark-core__outline", call_id="c4", path="note.md"),             # step 4
        {"content": "综合完成。"},                                                      # step 5: steps 1-3 fold
    ]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base) + FOLD, env=ENV,
                         files={"note.md": long_note})

    run_turn(server, "读完这篇笔记再做规划")

    final = fake_model.requests[-1]
    system = system_prompt(final)
    stubs = [m for m in final["messages"] if m.get("role") == "tool" and "已折叠" in str(m.get("content"))]

    assert len(stubs) >= 3, "the scenario must actually fold receipts, or it proves nothing"
    assert "## 当前任务计划" in system
    assert "- [~] 第 1 步：查证资料" in system

    assert save_manifest({
        "receipts_folded": len(stubs) >= 3,
        "plan_still_in_system_area": "## 当前任务计划" in system,
        "plan_survives_folding": "- [~] 第 1 步：查证资料" in system,
    }) == {"receipts_folded": True, "plan_still_in_system_area": True, "plan_survives_folding": True}


def test_an_empty_steps_list_clears_the_plan_immediately(start_serve, fake_model, save_manifest):
    fake_model.script = [
        tool_calls(("ark_plan", "c1", {"steps": plan_steps(2)})),
        tool_calls(("ark_plan", "c2", {"steps": []})),
        {"content": "好。"},
    ]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)

    seen = run_turn(server, "先规划又取消")
    receipts = [r["result"] for r in tool_results(seen)]

    assert plan_events(seen) == [{"steps": plan_steps(2)}, {"steps": []}]
    assert "## 当前任务计划" in system_prompt(fake_model.requests[1])
    assert "## 当前任务计划" not in system_prompt(fake_model.requests[2])
    assert "已清空当前任务计划" in receipts[1]

    assert save_manifest({
        "events_clear_to_empty": plan_events(seen)[-1] == {"steps": []},
        "section_gone_from_next_request": "## 当前任务计划" not in system_prompt(fake_model.requests[2]),
        "receipt_confirms_clear": "已清空当前任务计划" in receipts[1],
    }) == {"events_clear_to_empty": True, "section_gone_from_next_request": True,
           "receipt_confirms_clear": True}


def test_an_invalid_plan_is_refused_with_the_rule_it_violated(start_serve, fake_model, save_manifest):
    fake_model.script = [
        tool_calls(("ark_plan", "c1", {"steps": [{"title": "第一步", "status": "doing"}]})),
        tool_calls(("ark_plan", "c2", {"steps": [{"title": "第一步", "status": "pending"}]})),
        {"content": "好。"},
    ]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)

    seen = run_turn(server, "规划一个任务")
    results = tool_results(seen)

    assert results[0]["state"] == "failed"
    assert "status" in results[0]["result"] and "doing" in results[0]["result"]
    assert results[1]["state"] == "ok"  # the model corrected itself and the turn went on
    assert "- [ ] 第一步" in system_prompt(fake_model.requests[2])

    assert save_manifest({
        "refused": results[0]["state"] == "failed",
        "names_field_and_value": "status" in results[0]["result"] and "doing" in results[0]["result"],
        "retry_succeeded": results[1]["state"] == "ok",
        "plan_written_after_retry": "- [ ] 第一步" in system_prompt(fake_model.requests[2]),
    }) == {"refused": True, "names_field_and_value": True, "retry_succeeded": True,
           "plan_written_after_retry": True}


def test_a_repeated_identical_plan_update_is_answered_not_short_circuited(
    start_serve, fake_model, save_manifest
):
    """The repeat-read guard exempts `ark_plan`: each call answers this step's plan."""
    same_steps = plan_steps(2)
    fake_model.script = [
        tool_calls(("ark_plan", "c1", {"steps": same_steps})),
        tool_calls(("ark_plan", "c2", {"steps": same_steps})),
        {"content": "好。"},
    ]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)

    seen = run_turn(server, "更新两次相同的计划")
    receipts = [r["result"] for r in tool_results(seen)]

    assert len(plan_events(seen)) == 2  # the panel hears both updates
    assert all("已更新当前任务计划" in receipt for receipt in receipts)
    assert not any("短路" in receipt for receipt in receipts)

    assert save_manifest({
        "both_answered": all("已更新当前任务计划" in receipt for receipt in receipts),
        "two_panel_events": len(plan_events(seen)) == 2,
        "no_short_circuit": not any("短路" in receipt for receipt in receipts),
    }) == {"both_answered": True, "two_panel_events": True, "no_short_circuit": True}


def test_the_plan_is_gone_from_the_next_turn_in_the_same_session(
    start_serve, fake_model, save_manifest
):
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=plan_steps(2)),
        {"content": "第一轮完成。"},
    ]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)

    run_turn(server, "开始一个长任务", session_id="same-session")
    assert "## 当前任务计划" in system_prompt(fake_model.requests[1])

    fake_model.script = [{"content": "直接回答。"}]
    run_turn(server, "换个普通问题", session_id="same-session")

    assert "## 当前任务计划" not in system_prompt(fake_model.requests[2])

    assert save_manifest({
        "plan_set_in_turn_one": "## 当前任务计划" in system_prompt(fake_model.requests[1]),
        "next_turn_clean": "## 当前任务计划" not in system_prompt(fake_model.requests[2]),
    }) == {"plan_set_in_turn_one": True, "next_turn_clean": True}


def test_ark_plan_is_always_mounted_even_when_disclosure_hides_everything_else(
    start_serve, fake_model, save_manifest
):
    """Progressive disclosure hides the plugin group but never the planning slot."""
    toml = (
        CORE_TOML.format(api_base=fake_model.api_base)
        + '\n[plugins]\nenabled = ["tasks"]\n'
        + '\n[agent]\ntool_disclosure_threshold = 5\n'
    )
    fake_model.script = [{"content": "好。"}]
    server = start_serve(toml=toml, env=ENV,
                         files={"Ark 工作区/tasks/one.md": "---\nid: t\ntitle: 读\nstatus: doing\n---\n\n描述。\n"})

    run_turn(server, "今天有什么安排")
    request = fake_model.requests[0]
    offered = {tool["function"]["name"] for tool in request.get("tools") or []}

    assert "mcp__ark-core__tasks_list_tasks" not in offered  # disclosure is actually on
    assert "ark_plan" in offered
    assert "ark_load_skill" in offered and "ark_enable_toolset" in offered
    schema = next(tool["function"]["parameters"] for tool in request["tools"]
                  if tool["function"]["name"] == "ark_plan")
    steps = schema["properties"]["steps"]
    assert steps["type"] == "array" and steps["maxItems"] == 20
    assert steps["items"]["required"] == ["title", "status"]
    assert steps["items"]["properties"]["status"]["enum"] == [
        "pending", "in_progress", "done", "skipped"]

    assert save_manifest({
        "disclosure_on": "mcp__ark-core__tasks_list_tasks" not in offered,
        "plan_always_mounted": "ark_plan" in offered,
        "schema_cap_and_statuses": steps["maxItems"] == 20
        and steps["items"]["properties"]["status"]["enum"] == [
            "pending", "in_progress", "done", "skipped"],
    }) == {"disclosure_on": True, "plan_always_mounted": True, "schema_cap_and_statuses": True}


def test_the_panel_sees_the_plan_events_in_stream_order(start_serve, fake_model, save_manifest):
    """`ark.plan` arrives before the receipt of the same call, and only on success."""
    fake_model.script = [
        tool_call("ark_plan", call_id="c1", steps=[{"title": "读笔记", "status": "done",
                                                    "anchor": "note.md 第 1 行"}]),
        {"content": "好。"},
    ]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)

    seen = run_turn(server, "记录一下进度")
    kinds = [event for event, _ in seen]

    assert kinds.index("ark.plan") < kinds.index("ark.tool_result")
    assert plan_events(seen) == [{"steps": [
        {"title": "读笔记", "status": "done", "anchor": "note.md 第 1 行"}]}]

    assert save_manifest({
        "event_precedes_receipt": kinds.index("ark.plan") < kinds.index("ark.tool_result"),
        "anchor_travels_to_panel": plan_events(seen)[0]["steps"][0]["anchor"] == "note.md 第 1 行",
    }) == {"event_precedes_receipt": True, "anchor_travels_to_panel": True}
