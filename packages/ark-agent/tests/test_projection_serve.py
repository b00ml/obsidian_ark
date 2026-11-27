"""The projection view through a real `ark serve`: what the model received, over several turns.

Every observation is public: the request bodies FakeModel recorded and the files under `.ark/`.
Nothing here imports `ark_agent.projection`; the promise is about the request the model got.
"""

import json
from pathlib import Path

from test_confirmation import CORE_TOML, ENV, chat, events, setup, tool_call, tool_calls
from test_operation_isolation_serve import mcp

NOTE_LINES = 300
LONG_NOTE = "\n".join(f"第 {i} 行：方舟计划的过程记录，用来验证折叠。" for i in range(1, NOTE_LINES + 1))

#: Long enough that its outline is over the fold threshold on its own: many sections, each with a
#: title worth anchoring, which is what makes an outline receipt big in the first place.
HEADED_NOTE = "".join(
    f"## 第 {section} 节\n\n"
    + "".join(f"第 {section} 节的第 {line} 行：方舟计划的过程记录。\n" for line in range(1, 9))
    + "\n"
    for section in range(1, 30)
)


def toml(api_base: str, *, core_keys: str = "", agent_keys: str = "") -> str:
    """The `toml` argument for `start_serve`.

    `start_serve` leaves `[core]` open and appends this text, so Core keys go first (before
    CORE_TOML's `[model]`); a second `[core]` header would be a duplicate table.
    """
    body = f"{core_keys}\n" + CORE_TOML.format(api_base=api_base)
    return body + (f"\n[agent]\n{agent_keys}\n" if agent_keys else "")


def run_turn(server, text, session_id="projection-chat"):
    client, response = chat(server, text=text, session_id=session_id)
    with client, response as stream:
        assert stream.status_code == 200
        return list(events(stream))


def tool_message(request, call_id):
    for message in request["messages"]:
        if message.get("role") == "tool" and message.get("tool_call_id") == call_id:
            return message["content"]
    raise AssertionError(f"no tool message for {call_id}")


def traces(vault: Path) -> list[dict]:
    paths = sorted((vault / ".ark" / "traces").rglob("*.json"), key=lambda p: p.stat().st_mtime)
    return [json.loads(path.read_text(encoding="utf-8")) for path in paths]


def test_a_stale_read_folds_but_the_buffer_and_the_trace_keep_it(
    start_serve, fake_model, save_manifest
):
    """Turn 1 reads a 300-line note; the next turn must receive a stub naming it and its length.

    The two things that must not collapse into each other: the model's view (folded) and the
    turn's own record (the raw receipt, kept where it was read).
    """
    server = start_serve(
        toml=toml(fake_model.api_base, agent_keys="fold_char_threshold = 800"),
        env=ENV,
        files={"长笔记.md": LONG_NOTE},
    )
    fake_model.script = [
        tool_call("mcp__ark-core__read", "call_read", path="长笔记.md"),
        {"content": "读完了，共 300 行。"},
        {"content": "根据记录，过程是完整的。"},
    ]

    first = run_turn(server, "读一下长笔记")
    read_result = next(data for event, data in first if event == "ark.tool_result")
    # The client sees the whole receipt: the fold is a projection, not a mutation.
    assert "第 1 行：方舟计划的过程记录" in read_result["result"]

    run_turn(server, "接着说")

    stub = tool_message(fake_model.requests[-1], "call_read")
    assert "已折叠" in stub
    assert "第 1 行：方舟计划的过程记录" not in stub
    # The anchors: which note, how long it is, and the call it stands for.
    assert "长笔记.md" in stub
    assert f"共 {NOTE_LINES} 行" in stub
    assert "mcp__ark-core__read" in stub

    reading = traces(server.vault)[0]
    assert "第 1 行：方舟计划的过程记录" in reading["steps"][0]["tool_calls"][0]["result"]
    # The tool message a later turn's recorded prompt holds is the stub the model actually saw.
    later = traces(server.vault)[1]
    assert any(
        "已折叠" in str(m.get("content") or "") for m in later["prompt"]["messages"] if m["role"] == "tool"
    )

    assert save_manifest(
        {
            "client_saw_the_body": "第 1 行" in read_result["result"],
            "model_saw_a_stub": "已折叠" in stub,
            "stub_names_the_note": "长笔记.md" in stub,
            "stub_states_the_length": f"共 {NOTE_LINES} 行" in stub,
            "trace_kept_the_receipt": "第 1 行" in reading["steps"][0]["tool_calls"][0]["result"],
        }
    ) == {
        "client_saw_the_body": True,
        "model_saw_a_stub": True,
        "stub_names_the_note": True,
        "stub_states_the_length": True,
        "trace_kept_the_receipt": True,
    }


def test_a_stale_outline_receipt_folds_to_its_anchors(start_serve, fake_model, tmp_path):
    """`outline` is a read whose whole point is its numbers: a stub must keep exactly those.

    An outline of a long note is a large JSON receipt naming every heading. Later turns need the
    path, the line count, the content hash and a couple of heading anchors - enough to know the
    shape is already known and to re-read a range - not the whole tree again.
    """
    server, _ = setup(
        start_serve,
        fake_model,
        tmp_path,
        toml_extra="\n[agent]\nfold_char_threshold = 200\n",
        files={"长笔记.md": HEADED_NOTE},
    )
    # Discover the real receipt first, so the stub is judged against the numbers Core published.
    listed = mcp(server, "outline", {"path": "长笔记.md"})
    shape = json.loads(listed.content[0].text)
    assert len(listed.content[0].text) > 200  # over the threshold, so it is foldable at all
    assert shape["headings"]

    fake_model.script = [
        tool_call("mcp__ark-core__outline", "c1", path="长笔记.md"),
        {"content": "看完了结构。"},
        {"content": "接着说。"},
    ]
    run_turn(server, "看下长笔记的结构")
    run_turn(server, "接着说")

    stub = tool_message(fake_model.requests[-1], "c1")
    assert "已折叠" in stub
    assert "长笔记.md" in stub
    assert f"共 {shape['total_lines']} 行" in stub
    assert shape["content_hash"][:8] in stub
    # A couple of heading anchors: enough to aim a `read(range=...)` without rebuilding the tree.
    anchor = shape["headings"][0]
    assert anchor["title"] in stub
    assert f"[{anchor['start_line']}, {anchor['end_line']}]" in stub
    # The tree itself is gone: the stub is not a compressed outline.
    assert "第 1 行：方舟计划的过程记录" not in stub
    assert len(stub) < len(listed.content[0].text)


def test_a_write_receipt_is_never_folded(start_serve, fake_model, tmp_path):
    """A write's receipt is the evidence a change happened; folding it away would be a lie."""
    fake_model.script = [
        tool_calls(
            ("mcp__ark-core__write", "c1", {"path": "notes/新.md", "content": "内容" * 200, "mode": "create"}),
            ("mcp__ark-core__read", "c2", {"path": "长笔记.md"}),
        ),
        {"content": "建好了。"},
        {"content": "再答一次。"},
    ]
    server, _ = setup(
        start_serve,
        fake_model,
        tmp_path,
        toml_extra="\n[agent]\nfold_char_threshold = 100\n",
        files={"长笔记.md": LONG_NOTE},
    )

    run_turn(server, "建一篇并读长的")
    run_turn(server, "接着说")
    request = fake_model.requests[-1]

    written = tool_message(request, "c1")
    assert written == "wrote notes/新.md"
    assert "已折叠" not in written
    # The long read from the same turn is folded: the rule is about kind, not about age alone.
    assert "已折叠" in tool_message(request, "c2")


def test_an_overlong_receipt_arrives_as_a_structure_aware_envelope(
    start_serve, fake_model, save_manifest
):
    """A note over `max_tool_result_chars` keeps its head and its closing conclusion."""
    lines = [f"第 {i} 行：过程。" for i in range(1, 500)]
    lines.append("结论：方舟计划在三月启动。")
    total_lines = len(lines)
    server = start_serve(
        toml=toml(fake_model.api_base, agent_keys="max_tool_result_chars = 2500"),
        env=ENV,
        files={"长过程.md": "\n".join(lines)},
    )
    fake_model.script = [tool_call("mcp__ark-core__read", "c1", path="长过程.md"), {"content": "读完了。"}]

    seen = run_turn(server, "读一下长过程")
    result = next(data for event, data in seen if event == "ark.tool_result")["result"]

    assert len(result) <= 2500
    assert result.startswith("第 1 行：过程。")
    assert result.rstrip().endswith("结论：方舟计划在三月启动。")
    assert "中间省略" in result
    # The model received that same body, behind the one navigation header the view adds.
    sent = tool_message(fake_model.requests[-1], "c1")
    assert sent == f"[read 长过程.md 第 1–{total_lines} 行 / 共 {total_lines} 行]\n\n{result}"

    assert save_manifest(
        {
            "within_the_cap": len(result) <= 2500,
            "head_kept": result.startswith("第 1 行：过程。"),
            "conclusion_kept": "结论：方舟计划在三月启动。" in result,
            "omission_stated": "中间省略" in result,
            "model_saw_the_same_body": sent.endswith(result),
        }
    ) == {
        "within_the_cap": True,
        "head_kept": True,
        "conclusion_kept": True,
        "omission_stated": True,
        "model_saw_the_same_body": True,
    }


def test_a_search_hit_list_over_the_cap_keeps_whole_hits(
    start_serve, fake_model, tmp_path, save_manifest
):
    """A JSON receipt loses whole items and says how many, so the model never reads half a hit."""
    server, _ = setup(
        start_serve,
        fake_model,
        tmp_path,
        toml_extra="\n[agent]\nmax_tool_result_chars = 400\n",
        files={f"命中{i:02d}.md": f"# 命中{i:02d}\n方舟计划第 {i} 条。\n" for i in range(30)},
    )
    fake_model.script = [
        tool_call("mcp__ark-core__search", "c1", query="方舟计划", limit=30),
        {"content": "搜到了。"},
    ]

    seen = run_turn(server, "搜一下方舟计划")
    result = next(data for event, data in seen if event == "ark.tool_result")["result"]

    assert len(result) <= 400
    *hits, marker = json.loads(result)
    assert hits and all(isinstance(hit.get("path"), str) for hit in hits)
    assert marker["_omitted"]["omitted"] == marker["_omitted"]["total"] - len(hits)

    assert save_manifest(
        {
            "within_the_cap": len(result) <= 400,
            "whole_hits_only": all("path" in hit for hit in hits),
            "omission_counted": marker["_omitted"]["omitted"] == marker["_omitted"]["total"] - len(hits),
        }
    ) == {"within_the_cap": True, "whole_hits_only": True, "omission_counted": True}


def test_a_full_trace_records_the_view_and_the_raw_receipt(start_serve, fake_model, save_manifest):
    """`full` answers two different questions from one file: what was sent, and what came back."""
    server = start_serve(
        toml=toml(
            fake_model.api_base,
            core_keys='trace = "full"',
            agent_keys="fold_char_threshold = 800",
        ),
        env=ENV,
        files={"长笔记.md": LONG_NOTE},
    )
    fake_model.script = [
        tool_call("mcp__ark-core__read", "c1", path="长笔记.md"),
        {"content": "读完了。"},
        {"content": "再答一次。"},
    ]

    run_turn(server, "读一下长笔记")
    run_turn(server, "接着说")

    reading, answering = traces(server.vault)

    # The view of a request, standing area included: the trace's prompt is what step 1 sent.
    assert reading["steps"][0]["view"][0]["role"] == "system"
    assert "常驻层" in str(reading["steps"][0]["view"][0]["content"])
    # The receipt as it arrived, at the step that fetched it.
    assert "第 1 行：方舟计划的过程记录" in reading["steps"][0]["tool_calls"][0]["result"]
    # And on the later turn: a stub in the view, with the size it replaced recorded beside it.
    folded = answering["steps"][0]["projection"]["folded"]
    assert [entry["call_id"] for entry in folded] == ["c1"]
    assert folded[0]["original_chars"] == len(LONG_NOTE)

    assert save_manifest(
        {
            "view_has_the_system_area": "常驻层" in str(reading["steps"][0]["view"][0]["content"]),
            "receipt_kept": "第 1 行" in reading["steps"][0]["tool_calls"][0]["result"],
            "later_view_is_folded": [e["call_id"] for e in folded] == ["c1"],
            "folded_size_recorded": folded[0]["original_chars"] == len(LONG_NOTE),
        }
    ) == {
        "view_has_the_system_area": True,
        "receipt_kept": True,
        "later_view_is_folded": True,
        "folded_size_recorded": True,
    }


def test_traces_rotate_to_the_configured_limit_through_the_service(start_serve, fake_model, save_manifest):
    """`core.trace_keep_last = 2` leaves two traces after four turns, with no operator command."""
    server = start_serve(
        toml=toml(fake_model.api_base, core_keys='trace = "full"\ntrace_keep_last = 2'),
        env=ENV,
    )
    fake_model.script = [{"content": f"第 {i} 答。"} for i in range(4)]

    for index in range(4):
        run_turn(server, f"第 {index} 问")

    kept = traces(server.vault)
    assert len(kept) == 2
    assert all(doc["ended_at"] for doc in kept)
    # The service is still healthy afterwards: rotation touched only its own directory.
    assert mcp(server, "read", {"path": "note.md"}).content

    assert save_manifest(
        {
            "traces_kept": len(kept),
            "all_whole": all(doc["ended_at"] for doc in kept),
            "server_still_serves": bool(mcp(server, "read", {"path": "note.md"}).content),
        }
    ) == {"traces_kept": 2, "all_whole": True, "server_still_serves": True}
