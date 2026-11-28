"""Read-only batches, the same-turn re-read guard and the graceful step-limit wrap-up.

Three promises, all observed from outside a real `ark serve`:

- a step whose tool calls are all trusted, confirmation-free, concurrency-safe reads runs them
  together, while the events and tool messages still follow the original call order;
- a batch holding a write, a call needing confirmation or an outside `mcp.json` tool stays one
  call at a time, even when `[actions] auto_approve` lets it skip the card;
- repeating an identical read inside one turn is cut short with a correction instead of spending
  another step, unless the earlier receipt failed or has been folded out of the model's view;
- repeated empty retrievals get a shorter-or-different-query hint;
- running out of steps ends in a tool-less summary of what was gathered, or - when the budget is
  spent - an honest report of the stage the turn reached, never in a discarded turn.

The instruments are the documented ones: plugin tools whose declarations and call log are the
test's own (`side_effect="read"` with a recorded call), a fake external stdio MCP server, and
`FakeModel` scripting every tool call.
"""

import json
import sys
import time

from ark_testkit.fake_mcp_server import create_fake_server
from test_confirmation import ENV, chat, events, tool_call, tool_calls
from test_tool_timeout_serve import install_plugin

CALLING_READ_TOOLS = '''
import asyncio
import os
import pathlib


def _log(line):
    with pathlib.Path(os.environ["ARK_TEST_CALL_LOG"]).open("a", encoding="utf-8") as stream:
        stream.write(line + "\\n")


def setup(ctx):
    async def scan(note: str = ""):
        _log("scan:" + note)
        return f"scanned {note}"

    async def long_scan(note: str = ""):
        _log("long_scan:" + note)
        return f"scanned {note}: " + ("记录" * 200)

    async def slow_scan(note: str = "", delay: float = 0.0):
        _log("start:" + note)
        await asyncio.sleep(float(delay))
        _log("end:" + note)
        return f"slow scanned {note}"

    ctx.tools("scan", scan, description="Read one note and record the call", side_effect="read")
    ctx.tools("long_scan", long_scan, description="Read a long note and record the call", side_effect="read")
    ctx.tools("slow_scan", slow_scan, description="Read after a pause, recording start and end", side_effect="read")
'''


def agent_toml(
    api_base: str,
    *,
    core_keys: str = "",
    agent_keys: str = "",
    budget: str = "session_tokens = 100000\ndaily_tokens = 100000",
    plugins: tuple[str, ...] = (),
) -> str:
    """`start_serve`'s `toml` argument, already inside the `[core]` table it opens.

    Core keys must come first (a second `[core]` header is a duplicate table), then the model,
    the budget, `[agent]` and `[plugins]`.
    """
    body = (core_keys + "\n") if core_keys else ""
    body += f'[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
    body += f"[budget.agent]\n{budget}\n\n"
    if agent_keys:
        body += f"[agent]\n{agent_keys}\n\n"
    if plugins:
        body += "[plugins]\nenabled = " + json.dumps(list(plugins)) + "\n"
    return body


def install_counting_plugin(tmp_path, monkeypatch, call_log, name="counting"):
    """A plugin whose read tools append their own name to `call_log` when they really run."""
    monkeypatch.setenv("ARK_TEST_CALL_LOG", str(call_log))
    install_plugin(tmp_path, monkeypatch, name, CALLING_READ_TOOLS)
    return f"mcp__ark-core__{name}_"


def setup_ext(start_serve, fake_model, tmp_path, tools, *, sleep=None):
    """Start `ark serve` with a fake external `mcp.json` server, all of its tools auto-approved."""
    call_log = tmp_path / "calls.json"
    script = tmp_path / "fake_server.py"
    script.write_text(create_fake_server(call_log, list(tools), sleep=sleep), encoding="utf-8")
    mcp_json = {"mcpServers": {"ext": {"command": sys.executable, "args": [str(script)]}}}
    server = start_serve(
        toml=agent_toml(fake_model.api_base) + '\n[actions]\nauto_approve = ["mcp__ext__*"]\n',
        env=ENV,
        files={"mcp.json": json.dumps(mcp_json)},
    )
    return server, call_log


def ext_calls(call_log) -> list[dict]:
    if not call_log.exists():
        return []
    return json.loads(call_log.read_text(encoding="utf-8"))


def calls(call_log) -> list[str]:
    if not call_log.exists():
        return []
    return [line for line in call_log.read_text(encoding="utf-8").splitlines() if line]


def results(seen) -> list[dict]:
    return [data for event, data in seen if event == "ark.tool_result"]


def tool_events(seen) -> list[tuple[str, str]]:
    """The tool-related SSE events in the order they arrived: (event, call_id)."""
    return [(event, data["call_id"]) for event, data in seen if event in ("ark.tool_call", "ark.tool_result")]


def tool_messages(request) -> list[dict]:
    return [message for message in request["messages"] if message.get("role") == "tool"]


def turn(server, text, session_id):
    client, response = chat(server, text=text, session_id=session_id)
    with client, response as stream:
        assert stream.status_code == 200
        return list(events(stream))


def session_turn(server, session_id, timeout=30) -> dict:
    path = server.vault / ".ark" / "sessions" / f"{session_id}.json"
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists():
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("turns"):
                return record["turns"][-1]
        time.sleep(0.2)
    raise AssertionError(f"no turn was stored for {session_id}")


def traces(server) -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8"))
            for path in sorted((server.vault / ".ark" / "traces").rglob("*.json"))]


def test_an_identical_read_in_the_same_turn_is_cut_short_with_a_correction(
    start_serve, fake_model, tmp_path, monkeypatch
):
    """The second call with the same arguments names the earlier receipt instead of running again."""
    call_log = tmp_path / "calls.log"
    prefix = install_counting_plugin(tmp_path, monkeypatch, call_log)
    server = start_serve(
        toml=agent_toml(fake_model.api_base, plugins=("counting",)),
        env=ENV,
    )
    fake_model.script = [
        tool_call(f"{prefix}scan", "c1", note="a.md"),
        tool_call(f"{prefix}scan", "c2", note="a.md"),
        {"content": "已经拿到了 a.md 的内容。"},
    ]

    seen = turn(server, "读两次 a.md", "guard-repeat")

    first, second = results(seen)
    assert first["state"] == "ok" and "scanned a.md" in first["result"]
    assert second["state"] == "not_run"  # the tool never ran a second time
    assert second["ok"] is False
    assert "a.md" in second["result"] and "counting_scan" in second["result"]
    # The receipt is still in the view, so the correction can point at it.
    assert calls(call_log) == ["scan:a.md"]
    follow_up = fake_model.requests[-1]
    sent = [message["content"] for message in tool_messages(follow_up)]
    assert sent[0] == first["result"]
    assert sent[1] == second["result"]
    assert "已经用完全相同的参数调用过" in second["result"]
    assert "直接使用已有的结果即可" in second["result"]


def test_a_repeated_read_is_allowed_again_once_its_receipt_is_folded(
    start_serve, fake_model, tmp_path, monkeypatch
):
    """A stub is not evidence, so an identical call is allowed to fetch the body again."""
    call_log = tmp_path / "calls.log"
    prefix = install_counting_plugin(tmp_path, monkeypatch, call_log)
    server = start_serve(
        toml=agent_toml(
            fake_model.api_base,
            agent_keys="fold_char_threshold = 100\nkeep_recent_steps = 1",
            plugins=("counting",),
        ),
        env=ENV,
    )
    fake_model.script = [
        tool_call(f"{prefix}long_scan", "c1", note="长.md"),
        tool_call(f"{prefix}scan", "c2", note="b.md"),
        tool_call(f"{prefix}long_scan", "c3", note="长.md"),
        {"content": "读完了。"},
    ]

    seen = turn(server, "读长的，再读别的，再读长的", "guard-folded")

    assert calls(call_log) == ["long_scan:长.md", "scan:b.md", "long_scan:长.md"]
    states = [result["state"] for result in results(seen)]
    assert states == ["ok", "ok", "ok"]  # nothing was cut short
    # The reason it was allowed: what the model had was a stub, not the note.
    third_request = fake_model.requests[2]
    stubs = [m["content"] for m in tool_messages(third_request) if "已折叠" in m["content"]]
    assert stubs and "长.md" in stubs[0]


def test_an_all_read_batch_runs_together_and_still_reports_in_call_order(
    start_serve, fake_model, tmp_path, monkeypatch
):
    """Three slow reads overlap, and both events and messages keep the order they were asked in."""
    call_log = tmp_path / "calls.log"
    prefix = install_counting_plugin(tmp_path, monkeypatch, call_log)
    server = start_serve(toml=agent_toml(fake_model.api_base, plugins=("counting",)), env=ENV)
    fake_model.script = [
        tool_calls(
            (f"{prefix}slow_scan", "c1", {"note": "一", "delay": 0.6}),
            (f"{prefix}slow_scan", "c2", {"note": "二", "delay": 0.6}),
            (f"{prefix}slow_scan", "c3", {"note": "三", "delay": 0.6}),
        ),
        {"content": "三篇都读完了。"},
    ]

    seen = turn(server, "读三篇", "parallel-all-read")

    assert [result["state"] for result in results(seen)] == ["ok", "ok", "ok"]
    # Events and messages follow the original tool_calls index order, not completion order.
    assert [call_id for event, call_id in tool_events(seen) if event == "ark.tool_call"] == ["c1", "c2", "c3"]
    assert [call_id for event, call_id in tool_events(seen) if event == "ark.tool_result"] == ["c1", "c2", "c3"]
    sent = [message["content"] for message in tool_messages(fake_model.requests[-1])]
    assert [content.split("slow scanned ")[-1] for content in sent] == ["一", "二", "三"]
    # All three reads were in flight before any of them answered: the batch ran as one.
    starts = [index for index, line in enumerate(calls(call_log)) if line.startswith("start:")]
    ends = [index for index, line in enumerate(calls(call_log)) if line.startswith("end:")]
    assert len(starts) == 3 and len(ends) == 3
    assert max(starts) < min(ends)


def test_a_batch_holding_a_write_stays_strictly_serial(start_serve, fake_model, tmp_path, monkeypatch):
    """One write in the batch means every call in it waits its turn."""
    call_log = tmp_path / "calls.log"
    prefix = install_counting_plugin(tmp_path, monkeypatch, call_log)
    server = start_serve(toml=agent_toml(fake_model.api_base, plugins=("counting",)), env=ENV)
    fake_model.script = [
        tool_calls(
            (f"{prefix}slow_scan", "c1", {"note": "一", "delay": 0.3}),
            ("mcp__ark-core__write", "c2", {"path": "新.md", "content": "内容", "mode": "create"}),
            (f"{prefix}slow_scan", "c3", {"note": "二", "delay": 0.3}),
        ),
        {"content": "写好了。"},
    ]

    seen = turn(server, "读一篇写一篇再读一篇", "serial-write")

    assert [call_id for event, call_id in tool_events(seen) if event == "ark.tool_call"] == ["c1", "c2", "c3"]
    assert (server.vault / "新.md").read_text(encoding="utf-8") == "内容"
    # Each read finished before the next call began: nothing in this batch overlapped.
    log = calls(call_log)
    assert log[0].startswith("start:") and log[1].startswith("end:")
    assert log[2].startswith("start:") and log[3].startswith("end:")


def test_an_auto_approved_outside_tool_never_joins_a_parallel_batch(
    start_serve, fake_model, tmp_path, save_manifest
):
    """`auto_approve` skips the card; it does not grant a third-party tool concurrent execution."""
    server, call_log = setup_ext(
        start_serve, fake_model, tmp_path, ["read_one", "read_two"], sleep={"read_one": 0.3, "read_two": 0.3}
    )
    fake_model.script = [
        tool_calls(
            ("mcp__ext__read_one", "c1", {"path": "a.md"}),
            ("mcp__ext__read_two", "c2", {"path": "b.md"}),
        ),
        {"content": "done"},
    ]

    seen = turn(server, "read both", "serial-external")

    assert [result["state"] for result in results(seen)] == ["ok", "ok"]
    assert [call["tool"] for call in ext_calls(call_log)] == ["read_one", "read_two"]

    assert save_manifest(
        {
            "no_confirmation_cards": [data for event, data in seen if event == "ark.pending_action"] == [],
            "both_ran_in_order": [call["tool"] for call in ext_calls(call_log)] == ["read_one", "read_two"],
        }
    ) == {"no_confirmation_cards": True, "both_ran_in_order": True}


def test_repeated_empty_retrievals_get_a_shorter_query_hint(start_serve, fake_model):
    """The configured number of misses in a row earns the guidance; an earlier hit resets the count."""
    server = start_serve(
        toml=agent_toml(fake_model.api_base, agent_keys="empty_search_threshold = 2"),
        env=ENV,
        files={"有.md": "# 有\n方舟计划在这里。\n"},
    )
    fake_model.script = [
        tool_call("mcp__ark-core__search", "c1", query="完全不存在的词一"),
        tool_call("mcp__ark-core__search", "c2", query="方舟计划"),  # a hit resets the run
        tool_call("mcp__ark-core__search", "c3", query="完全不存在的词二"),
        tool_call("mcp__ark-core__search", "c4", query="完全不存在的词三"),
        {"content": "资料不足。"},
    ]

    seen = turn(server, "找找看", "empty-search")
    first, hit, third, fourth = results(seen)

    assert "拆短" not in first["result"]  # one miss is not a pattern
    assert "拆短" not in hit["result"]
    assert "拆短" not in third["result"]  # a fresh run of one
    assert "拆短" in fourth["result"]  # the second miss in a row
    assert "如实说明没有找到" in fourth["result"]
    # The hint travels with the receipt the model reads.
    assert "拆短" in tool_messages(fake_model.requests[-1])[-1]["content"]


def test_running_out_of_steps_ends_in_a_tool_less_summary(start_serve, fake_model):
    """The last step is a summary of the evidence, not an error that discards the turn."""
    server = start_serve(
        toml=agent_toml(fake_model.api_base, agent_keys="max_steps = 2"),
        env=ENV,
        files={"甲.md": "# 甲\n方舟计划于三月启动。\n", "乙.md": "# 乙\n负责人是小林。\n"},
    )
    fake_model.script = [
        tool_call("mcp__ark-core__read", "c1", path="甲.md"),
        tool_call("mcp__ark-core__read", "c2", path="乙.md"),
        {"content": "已查到：方舟计划三月启动（甲.md），负责人小林（乙.md）。未核实：预算明细。"},
    ]

    seen = turn(server, "查一下方舟计划", "graceful-stop")

    assert [result["state"] for result in results(seen)] == ["ok", "ok"]
    assert [data for event, data in seen if event == "ark.error"] == []
    closing = "".join(
        data["choices"][0]["delta"].get("content", "")
        for event, data in seen
        if event == "chunk" and data["choices"][0]["delta"]
    )
    assert "三月启动" in closing and "未核实" in closing

    # The wrap-up request offered no tools and carried the instruction to summarise.
    wrap_up = fake_model.requests[-1]
    assert not wrap_up.get("tools")
    assert any("步数已经用完" in str(message.get("content", "")) for message in wrap_up["messages"])

    turn_record = session_turn(server, "graceful-stop")
    assert turn_record["stop_reason"] == "max_steps_graceful"
    (doc,) = traces(server)
    assert doc["stop_reason"] == "max_steps_graceful"
    # Both reads and the summary are in the record: nothing was thrown away.
    assert [call["tool"] for step in doc["steps"] for call in step["tool_calls"]] == [
        "mcp__ark-core__read",
        "mcp__ark-core__read",
    ]


def test_a_spent_budget_at_the_step_limit_reports_the_stage_instead_of_calling_out(start_serve, fake_model):
    """No budget for a summary call: say what the turn reached, and do not lose its records."""
    server = start_serve(
        toml=agent_toml(
            fake_model.api_base,
            agent_keys="max_steps = 2",
            budget="session_tokens = 300\ndaily_tokens = 100000",
        ),
        env=ENV,
        files={"甲.md": "# 甲\n方舟计划于三月启动。\n", "乙.md": "# 乙\n负责人是小林。\n"},
    )
    spent = {"prompt_tokens": 150, "completion_tokens": 50, "total_tokens": 200}
    fake_model.script = [
        {**tool_call("mcp__ark-core__read", "c1", path="甲.md"), "usage": spent},
        {**tool_call("mcp__ark-core__read", "c2", path="乙.md"), "usage": spent},
        {"content": "should never be asked for", "usage": spent},
    ]

    seen = turn(server, "查一下", "budget-stop")

    # The budget refusal is reported, and the stage the turn reached travels as the answer text.
    assert [data["code"] for event, data in seen if event == "ark.error"] == ["budget"]
    closing = "".join(
        data["choices"][0]["delta"].get("content", "")
        for event, data in seen
        if event == "chunk" and data["choices"][0]["delta"]
    )
    assert "mcp__ark-core__read" in closing
    assert "轨迹" in closing
    # Only the two working steps called the model; the wrap-up did not.
    assert len(fake_model.requests) == 2
    turn_record = session_turn(server, "budget-stop")
    assert turn_record["stop_reason"] == "budget_exhausted"
    assert turn_record["tools"] == [
        {"tool": "mcp__ark-core__read", "ok": True, "target": "甲.md"},
        {"tool": "mcp__ark-core__read", "ok": True, "target": "乙.md"},
    ]
