"""Progressive tool disclosure and the mounted Skill area, seen through a real `ark serve`.

Every observation is public: the tool schemas the FakeModel received on each step, the SSE
events, and the system message of each request. Nothing here reads an agent attribute.
"""

import json
import sys

from ark_testkit.fake_mcp_server import create_fake_server

from test_confirmation import CORE_TOML, ENV, chat, events, tool_call, tool_calls


#: A vault that publishes more tools than the threshold below, with no extension to start:
#: the `tasks` plugin adds six, so the surface is 18 Core + 6 plugin + 2 local meta tools.
TASKS = '\n[plugins]\nenabled = ["tasks"]\n'
DISCLOSE = '\n[agent]\ntool_disclosure_threshold = 5\n'
MOUNT_ALL = '\n[agent]\ntool_disclosure_threshold = 500\n'

TASK = """---
id: task-one
title: 读契约
status: doing
---

描述。
"""

DEMO_SKILL = """---
name: demo-collector
description: A demo skill that needs the tasks group
metadata:
  ark_toolsets: plugin:tasks
---

DEMO SKILL BODY MARKER
"""


def run_turn(server, text, session_id="toolset-chat"):
    """One streaming chat turn; returns the (event, data) pairs it emitted."""
    client, response = chat(server, text=text, session_id=session_id)
    with client, response as stream:
        assert stream.status_code == 200
        return list(events(stream))


def system_prompt(request) -> str:
    return "\n".join(m["content"] for m in request["messages"] if m["role"] == "system")


def group_summary(request) -> str:
    """Just the `tool_groups` section: the mounted Skill bodies name their groups in their own text."""
    text = system_prompt(request)
    start = text.find("## 未激活的工具组")
    if start == -1:
        return ""
    end = text.find("\n## ", start + 1)
    return text[start:] if end == -1 else text[start:end]


def offered(request) -> set[str]:
    """The tool names this model request carried schemas for."""
    return {tool["function"]["name"] for tool in request.get("tools") or []}


def tool_results(seen) -> list[dict]:
    return [data for event, data in seen if event == "ark.tool_result"]


def test_a_small_surface_mounts_every_tool_and_writes_no_group_summary(
    start_serve, fake_model, save_manifest
):
    """Below the threshold nothing is hidden: every schema travels and the summary stays empty."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base) + MOUNT_ALL, env=ENV)

    run_turn(server, "读一下 note.md")
    request = fake_model.requests[0]
    names = offered(request)

    assert "mcp__ark-core__read" in names and "mcp__ark-core__write" in names
    assert "ark_load_skill" in names and "ark_enable_toolset" in names
    assert "未激活的工具组" not in system_prompt(request)

    assert save_manifest({
        "core_tools_mounted": sorted({"mcp__ark-core__read", "mcp__ark-core__write"} & names),
        "meta_tools_mounted": sorted({"ark_load_skill", "ark_enable_toolset"} & names),
        "no_group_summary": "未激活的工具组" not in system_prompt(request),
        "model_requests": len(fake_model.requests),
    }) == {
        "core_tools_mounted": ["mcp__ark-core__read", "mcp__ark-core__write"],
        "meta_tools_mounted": ["ark_enable_toolset", "ark_load_skill"],
        "no_group_summary": True, "model_requests": 1,
    }


def test_a_large_surface_hides_the_plugin_group_behind_one_summary_line(
    start_serve, fake_model, save_manifest
):
    """Over the threshold only `core` mounts; the plugin is one line the model can act on."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + TASKS + DISCLOSE,
        env=ENV, files={"Ark 工作区/tasks/one.md": TASK})
    system = system_prompt(fake_model.requests[0]) if fake_model.requests else None

    run_turn(server, "今天有什么安排")

    request = fake_model.requests[0]
    names = offered(request)
    system = system_prompt(request)

    assert "mcp__ark-core__read" in names  # core stays mounted
    assert "ark_enable_toolset" in names and "ark_load_skill" in names  # so do the meta tools
    assert "mcp__ark-core__tasks_list_tasks" not in names  # hidden, not merely undescribed
    assert "plugin:tasks" in system and "6 个工具" in system
    assert "任务清单、今日到期与逾期" in system
    assert "ark_enable_toolset" in system

    assert save_manifest({
        "core_mounted": "mcp__ark-core__read" in names,
        "meta_mounted": sorted({"ark_load_skill", "ark_enable_toolset"} & names),
        "plugin_hidden": "mcp__ark-core__tasks_list_tasks" not in names,
        "summary_names_group": "plugin:tasks" in system,
        "summary_counts_tools": "6 个工具" in system,
        "summary_says_capability": "任务清单、今日到期与逾期" in system,
    }) == {
        "core_mounted": True,
        "meta_mounted": ["ark_enable_toolset", "ark_load_skill"],
        "plugin_hidden": True,
        "summary_names_group": True, "summary_counts_tools": True, "summary_says_capability": True,
    }


def test_enabling_a_group_refreshes_the_schemas_on_the_next_step(
    start_serve, fake_model, save_manifest
):
    """`ark_enable_toolset` takes effect for the following request, not the current one."""
    fake_model.script = [
        tool_call("ark_enable_toolset", groups=["plugin:tasks"]),
        tool_call("mcp__ark-core__tasks_list_tasks", call_id="call_list"),
        {"content": "看完了。"},
    ]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + TASKS + DISCLOSE,
        env=ENV, files={"Ark 工作区/tasks/one.md": TASK})

    seen = run_turn(server, "看看我排了哪些事")
    results = tool_results(seen)

    first, second, third = fake_model.requests
    assert "mcp__ark-core__tasks_list_tasks" not in offered(first)
    assert "mcp__ark-core__tasks_list_tasks" in offered(second)  # refreshed before the next call
    assert "已激活工具组" in results[0]["result"] and "下一步" in results[0]["result"]
    assert "task-one" in results[1]["result"]  # the tool really ran
    assert "plugin:tasks" not in group_summary(third)  # its summary line is gone once mounted

    assert save_manifest({
        "hidden_before": "mcp__ark-core__tasks_list_tasks" not in offered(first),
        "mounted_after": "mcp__ark-core__tasks_list_tasks" in offered(second),
        "receipt_names_next_step": "下一步" in results[0]["result"],
        "tool_ran": "task-one" in results[1]["result"],
        "summary_line_gone": "plugin:tasks" not in group_summary(third),
    }) == {
        "hidden_before": True, "mounted_after": True, "receipt_names_next_step": True,
        "tool_ran": True, "summary_line_gone": True,
    }


def test_a_hidden_tool_is_refused_at_execution_time_with_the_fix(
    start_serve, fake_model, save_manifest
):
    """A model can call a tool it was not offered. The call is refused, and the message says how."""
    fake_model.script = [
        tool_call("mcp__ark-core__tasks_list_tasks", call_id="call_sneak"),
        {"content": "好。"},
    ]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + TASKS + DISCLOSE,
        env=ENV, files={"Ark 工作区/tasks/one.md": TASK})

    seen = run_turn(server, "列一下我排的事")
    result = tool_results(seen)[0]

    assert "plugin:tasks" in result["result"]
    assert "ark_enable_toolset" in result["result"]
    assert "task-one" not in result["result"]  # it did not run

    assert save_manifest({
        "refused": "ark_enable_toolset" in result["result"],
        "names_the_group": "plugin:tasks" in result["result"],
        "did_not_run": "task-one" not in result["result"],
    }) == {"refused": True, "names_the_group": True, "did_not_run": True}


def test_a_url_in_the_first_message_pre_mounts_the_link_group(start_serve, fake_model, save_manifest):
    """A pasted link is the signal: the article group is mounted before the first request."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(
        toml='extensions = ["ark-article"]\n' + CORE_TOML.format(api_base=fake_model.api_base) + DISCLOSE,
        env=ENV)

    run_turn(server, "看看这篇 https://example.com/post 讲了什么")
    request = fake_model.requests[0]
    names = offered(request)

    assert "mcp__ark-core__article_fetch" in names
    assert "ext:ark-article" not in group_summary(request)  # mounted, so no summary line

    assert save_manifest({
        "article_tool_mounted": "mcp__ark-core__article_fetch" in names,
        "summary_line_gone": "ext:ark-article" not in group_summary(request),
        "model_requests": len(fake_model.requests),
    }) == {"article_tool_mounted": True, "summary_line_gone": True, "model_requests": 1}


def test_a_message_with_no_signal_mounts_no_extra_group(start_serve, fake_model, save_manifest):
    """No URL, no BV id, no feature word: nothing is mounted on a guess."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(
        toml='extensions = ["ark-article"]\n' + CORE_TOML.format(api_base=fake_model.api_base) + DISCLOSE,
        env=ENV)

    run_turn(server, "帮我看看这条笔记")
    request = fake_model.requests[0]

    assert "mcp__ark-core__article_fetch" not in offered(request)
    assert "ext:ark-article" in group_summary(request)

    assert save_manifest({
        "not_mounted": "mcp__ark-core__article_fetch" not in offered(request),
        "still_summarised": "ext:ark-article" in group_summary(request),
    }) == {"not_mounted": True, "still_summarised": True}


def test_loading_a_skill_activates_the_groups_its_frontmatter_declares(
    start_serve, fake_model, save_manifest
):
    """`metadata.ark_toolsets` links a shared Skill to the tools it needs, without a second step."""
    fake_model.script = [
        tool_calls(("ark_load_skill", "c1", {"name": "demo-collector"})),
        tool_call("mcp__ark-core__tasks_list_tasks", call_id="call_list"),
        {"content": "好。"},
    ]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + TASKS + DISCLOSE, env=ENV,
        files={"Ark 工作区/tasks/one.md": TASK,
               ".agents/skills/demo-collector/SKILL.md": DEMO_SKILL})

    seen = run_turn(server, "整理一下我的收集")
    results = tool_results(seen)

    first, second, _ = fake_model.requests
    assert "mcp__ark-core__tasks_list_tasks" not in offered(first)
    assert "mcp__ark-core__tasks_list_tasks" in offered(second)
    assert "plugin:tasks" in results[0]["result"]  # the receipt names what it activated
    assert "task-one" in results[1]["result"]

    assert save_manifest({
        "hidden_before": "mcp__ark-core__tasks_list_tasks" not in offered(first),
        "mounted_after": "mcp__ark-core__tasks_list_tasks" in offered(second),
        "receipt_names_group": "plugin:tasks" in results[0]["result"],
        "tool_ran": "task-one" in results[1]["result"],
    }) == {"hidden_before": True, "mounted_after": True, "receipt_names_group": True,
           "tool_ran": True}


def test_a_loaded_skill_body_stays_in_the_system_area_and_is_never_duplicated(
    start_serve, fake_model, save_manifest
):
    """The body lives in the system section; the tool message is a receipt, and a reload adds nothing."""
    fake_model.script = [
        tool_calls(("ark_load_skill", "c1", {"name": "demo-collector"})),
        tool_calls(("ark_load_skill", "c2", {"name": "demo-collector"})),
        {"content": "好。"},
    ]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + TASKS + DISCLOSE, env=ENV,
        files={".agents/skills/demo-collector/SKILL.md": DEMO_SKILL})

    seen = run_turn(server, "整理一下我的收集")
    results = tool_results(seen)
    final = fake_model.requests[-1]
    after_load = fake_model.requests[1:]  # the first request predates the load

    assert all("DEMO SKILL BODY MARKER" in system_prompt(request) for request in after_load)
    assert "DEMO SKILL BODY MARKER" not in system_prompt(fake_model.requests[0])
    assert system_prompt(final).count("DEMO SKILL BODY MARKER") == 1  # loaded twice, present once
    assert all("DEMO SKILL BODY MARKER" not in r["result"] for r in results)  # receipts, not bodies
    assert "已装载 Skill /demo-collector" in results[0]["result"]
    assert "已装载 Skill /demo-collector" in results[1]["result"]  # the reload is still answered

    assert save_manifest({
        "body_in_every_later_request": all(
            "DEMO SKILL BODY MARKER" in system_prompt(r) for r in after_load),
        "body_not_in_first_request": "DEMO SKILL BODY MARKER" not in system_prompt(fake_model.requests[0]),
        "body_appears_once": system_prompt(final).count("DEMO SKILL BODY MARKER"),
        "tool_messages_are_receipts": all(
            "DEMO SKILL BODY MARKER" not in r["result"] for r in results),
        "both_calls_answered": len(results),
    }) == {
        "body_in_every_later_request": True, "body_not_in_first_request": True,
        "body_appears_once": 1, "tool_messages_are_receipts": True, "both_calls_answered": 2,
    }


def test_a_slash_skill_activates_its_groups_before_the_first_request(
    start_serve, fake_model, save_manifest
):
    """`/demo-collector` is mounted server-side, so the group it declares must already be mounted."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + TASKS + DISCLOSE, env=ENV,
        files={"Ark 工作区/tasks/one.md": TASK,
               ".agents/skills/demo-collector/SKILL.md": DEMO_SKILL})

    run_turn(server, "/demo-collector 整理一下")
    request = fake_model.requests[0]

    assert "DEMO SKILL BODY MARKER" in system_prompt(request)
    assert "mcp__ark-core__tasks_list_tasks" in offered(request)
    assert "plugin:tasks" not in group_summary(request)

    assert save_manifest({
        "body_mounted": "DEMO SKILL BODY MARKER" in system_prompt(request),
        "declared_group_mounted": "mcp__ark-core__tasks_list_tasks" in offered(request),
        "summary_line_gone": "plugin:tasks" not in group_summary(request),
        "model_requests": len(fake_model.requests),
    }) == {"body_mounted": True, "declared_group_mounted": True, "summary_line_gone": True,
           "model_requests": 1}


def test_an_activated_group_stays_mounted_in_the_next_turn(start_serve, fake_model, save_manifest):
    """A later turn must not silently unmount what an earlier turn's Skill depends on."""
    fake_model.script = [tool_call("ark_enable_toolset", groups=["plugin:tasks"]), {"content": "好。"}]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + TASKS + DISCLOSE,
        env=ENV, files={"Ark 工作区/tasks/one.md": TASK})

    run_turn(server, "看看我排了哪些事", session_id="two-turns")
    fake_model.script = [{"content": "好。"}]
    run_turn(server, "接着刚才的说", session_id="two-turns")
    later = fake_model.requests[-1]

    assert "mcp__ark-core__tasks_list_tasks" in offered(later)
    assert "plugin:tasks" not in group_summary(later)

    assert save_manifest({
        "still_mounted": "mcp__ark-core__tasks_list_tasks" in offered(later),
        "summary_line_gone": "plugin:tasks" not in group_summary(later),
    }) == {"still_mounted": True, "summary_line_gone": True}


def test_the_meta_tools_are_local_and_need_no_confirmation(start_serve, fake_model, save_manifest):
    fake_model.script = [
        tool_calls(("ark_enable_toolset", "c1", {"groups": ["plugin:tasks"]})),
        {"content": "好。"},
    ]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + TASKS + DISCLOSE, env=ENV)

    seen = run_turn(server, "看看任务")

    assert [d for e, d in seen if e == "ark.pending_action"] == []
    assert json.loads(json.dumps(tool_results(seen)[0]["result"]))

    assert save_manifest({
        "no_pending_action": [d for e, d in seen if e == "ark.pending_action"] == [],
        "answered": bool(tool_results(seen)),
    }) == {"no_pending_action": True, "answered": True}


def test_an_activated_tool_still_answers_to_the_confirmation_rules(
    start_serve, fake_model, tmp_path, save_manifest
):
    """Activation decides what is *offered*. What may *run* is still the contract's decision.

    The group here is a plugin that publishes an `external_write` tool. Mounting it must not be a
    way around the confirmation card: enabling a group is not approving what is inside it.
    """
    call_log = tmp_path / "calls.jsonl"
    script = tmp_path / "fake_server.py"
    script.write_text(create_fake_server(call_log, ["write_file"]), encoding="utf-8")
    mcp_json = {"mcpServers": {"ext": {"command": sys.executable, "args": [str(script)]}}}
    fake_model.script = [
        tool_call("ark_enable_toolset", groups=["mcp:ext"]),
        tool_call("mcp__ext__write_file", call_id="call_write", path="a.md"),
        {"content": "好。"},
    ]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + DISCLOSE,
        env=ENV, files={"mcp.json": json.dumps(mcp_json)})

    seen = run_turn(server, "帮我写个文件")
    pending = [d for e, d in seen if e == "ark.pending_action"]

    assert "mcp__ext__write_file" in offered(fake_model.requests[1])  # the group was opened
    assert [p["tool"] for p in pending] == ["mcp__ext__write_file"]  # and the call still asks
    assert not call_log.exists()  # it has not run yet

    assert save_manifest({
        "mounted_by_activation": "mcp__ext__write_file" in offered(fake_model.requests[1]),
        "still_confirmed": [p["tool"] for p in pending] == ["mcp__ext__write_file"],
        "did_not_run": not call_log.exists(),
    }) == {"mounted_by_activation": True, "still_confirmed": True, "did_not_run": True}


def test_a_hidden_tool_is_refused_without_asking_the_user_to_approve_it(
    start_serve, fake_model, tmp_path, save_manifest
):
    """A call that can never run must not spend the user's attention on a confirmation card.

    The tool below is an `external_write` in a group nobody activated, so it is hidden from the
    model. A model can still call it - a stale plan, a name from a Skill body. Asking the user to
    approve a function that is not even loaded would be a decision that changes nothing, so the
    refusal has to come first and the card must not appear at all.
    """
    call_log = tmp_path / "calls.jsonl"
    script = tmp_path / "fake_server.py"
    script.write_text(create_fake_server(call_log, ["write_file"]), encoding="utf-8")
    mcp_json = {"mcpServers": {"ext": {"command": sys.executable, "args": [str(script)]}}}
    fake_model.script = [
        # Called without activating `mcp:ext` first.
        tool_call("mcp__ext__write_file", call_id="call_hidden", path="a.md"),
        {"content": "好。"},
    ]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + DISCLOSE,
        env=ENV, files={"mcp.json": json.dumps(mcp_json)})

    seen = run_turn(server, "帮我写个文件")
    outcomes = tool_results(seen)

    assert [d for e, d in seen if e == "ark.pending_action"] == []
    assert [o["state"] for o in outcomes] == ["failed"]
    assert "ark_enable_toolset" in outcomes[0]["result"]  # it names the way forward
    assert not call_log.exists()  # and the tool never ran

    assert save_manifest({
        "never_asked": [d for e, d in seen if e == "ark.pending_action"] == [],
        "refused": [o["state"] for o in outcomes] == ["failed"],
        "did_not_run": not call_log.exists(),
    }) == {"never_asked": True, "refused": True, "did_not_run": True}
