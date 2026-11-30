"""The private annotation toolset and the revise turn, seen from outside a real `ark serve`.

Spec 3b seam 2 (私有按需工具组与 revise 闭环). Four promises:

- the tools are invisible where they must be invisible (external `/mcp`) and free where they must
  be free (an ordinary turn on a small vault mounts no annotation schema and writes no summary
  line about the group);
- they appear when the turn is actually about annotations — a workbench focus with open remarks, a
  message that says 批注 / 改稿, or the model asking for the group by name;
- the read runs in the same all-read batch as `outline`, and the write joins the turn's operation,
  so one `undo` restores the note's text *and* reopens every remark the turn settled;
- a kept remark carries the Agent's `agent_note`, readable back through `GET /v1/annotations`.

Every observation is public: the schemas the FakeModel received, the SSE events, `git show`, the
note's bytes and the HTTP annotation list. Nothing here reads an agent attribute.
"""

import asyncio
import hashlib
import subprocess

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from ark_core import annotations as annotation_store

from test_confirmation import CORE_TOML, ENV, events, tool_call, tool_calls

NOTE = "# 长文\n\n第一段，用来做引言。\n\n## 小节\n\n需要删减的句子。\n\n## 另一节\n\n结尾。\n"
NOTE_PATH = "笔记/长文.md"

MOUNT_ALL = "\n[agent]\ntool_disclosure_threshold = 500\n"

LIST = "ark_annotations_list"
RESOLVE = "ark_annotations_resolve"


def run_turn(server, text, session_id="revise-chat", workbench=None):
    """One streaming chat turn; returns the (event, data) pairs it emitted."""
    body = {
        "model": "ark",
        "stream": True,
        "messages": [{"role": "user", "content": text}],
        "ark": {"session_id": session_id},
    }
    if workbench is not None:
        body["ark"]["workbench"] = workbench
    client = httpx.Client(headers=server.headers, timeout=60)
    context = client.stream("POST", f"{server.base}/v1/chat/completions", json=body)
    with client, context as stream:
        assert stream.status_code == 200, stream.read()
        return list(events(stream))


def call_tool(server, name: str, arguments: dict, timeout: float = 60):
    """One tool call over the real `/mcp` transport, with the service's own token."""

    async def run():
        async with httpx2.AsyncClient(headers=server.headers, timeout=timeout) as http:
            async with Client(streamable_http_client(server.base + "/mcp", http_client=http)) as client:
                return await client.call_tool(name, arguments)

    return asyncio.run(run())


def offered(request) -> set[str]:
    """The tool names this model request carried schemas for."""
    return {tool["function"]["name"] for tool in request.get("tools") or []}


def schema_of(request, name: str) -> dict:
    for tool in request.get("tools") or []:
        if tool["function"]["name"] == name:
            return tool["function"]["parameters"]
    raise AssertionError(f"{name} was not offered on this request")


def system_prompt(request) -> str:
    return "\n".join(m["content"] for m in request["messages"] if m["role"] == "system")


def group_summary(request) -> str:
    text = system_prompt(request)
    start = text.find("## 未激活的工具组")
    if start == -1:
        return ""
    end = text.find("\n## ", start + 1)
    return text[start:] if end == -1 else text[start:end]


def results(seen) -> list[dict]:
    return [data for event, data in seen if event == "ark.tool_result"]


def snapshots(seen) -> list[dict]:
    return [data for event, data in seen if event == "ark.snapshot" and data.get("commit")]


def git(vault, *args: str) -> str:
    # `core.quotepath=off`: a Chinese note path must come back as the path the vault stores, not
    # as an octal-escaped byte string, or every path comparison below would compare spelling.
    return subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        cwd=vault,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def git_log(vault) -> str:
    return git(vault, "log", "--format=%H %s")


def committed_files(vault, commit: str) -> set[str]:
    """The vault-relative paths one commit touched."""
    out = git(vault, "show", "--name-only", "--format=", commit)
    return {line for line in out.splitlines() if line.strip()}


def seed(server, text: str = NOTE, path: str = NOTE_PATH) -> None:
    target = server.vault / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def create_annotation(server, *, exact: str, comment: str, tag: str = "delete",
                      heading: str | None = "小节", line: int = 7) -> dict:
    """One remark on the seeded note, through the HTTP surface the panel uses."""
    note = (server.vault / NOTE_PATH).read_text(encoding="utf-8")
    before, _, after = note.partition(exact)
    payload = {
        "path": NOTE_PATH,
        "scope": "selection",
        "tag": tag,
        "anchor": {
            "exact": exact,
            "prefix": before[-32:],
            "suffix": after[:32],
            "heading": heading,
            "line_hint": [line, line],
            "base_hash": hashlib.sha256(note.encode("utf-8")).hexdigest(),
        },
        "comment": comment,
    }
    response = httpx.post(
        f"{server.base}/v1/annotations", json=payload, headers=server.headers, timeout=20
    )
    assert response.status_code == 200, response.text
    return response.json()


def list_annotations(server, **params) -> dict:
    response = httpx.get(
        f"{server.base}/v1/annotations", params=params, headers=server.headers, timeout=20
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_an_ordinary_turn_on_a_bare_vault_mounts_no_annotation_schema(
    start_serve, fake_model, save_manifest
):
    """Below the threshold, as on any normal conversation: no schema and no summary line.

    This is the zero-cost promise. The group is not merely hidden behind a summary row — that row
    is prompt text too — so nothing about it may reach the model at all.
    """
    fake_model.script = [{"content": "好。"}]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + MOUNT_ALL,
        env=ENV,
        files={NOTE_PATH: NOTE},
    )

    run_turn(server, "帮我看看这篇笔记写了什么")

    request = fake_model.requests[0]
    names = offered(request)
    assert "mcp__ark-core__read" in names  # the ordinary surface is unchanged
    assert LIST not in names and RESOLVE not in names
    # Not one byte of it: no schema, no summary line, no word in the system area. "Zero cost" has
    # to include the prompt text, or a group that mounts nothing still spends a line every turn.
    assert "annotation" not in system_prompt(request).casefold()
    assert "annotations" not in " ".join(names)

    assert save_manifest({
        "annotation_tools_mounted": sorted({LIST, RESOLVE} & names),
        "annotation_group_summarised": "annotations" in group_summary(request),
        "annotation_words_in_prompt": "annotation" in system_prompt(request).casefold(),
        "core_still_mounted": "mcp__ark-core__read" in names,
    }) == {
        "annotation_tools_mounted": [],
        "annotation_group_summarised": False,
        "annotation_words_in_prompt": False,
        "core_still_mounted": True,
    }


def test_open_remarks_in_the_workbench_focus_pre_mount_the_tools(
    start_serve, fake_model, save_manifest
):
    """A count above zero is the host saying "there is review work on this note"."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + MOUNT_ALL,
        env=ENV,
        files={NOTE_PATH: NOTE},
    )

    run_turn(
        server,
        "看看这篇",
        workbench={"active_note": {"path": NOTE_PATH, "open_annotations_count": 2}},
    )

    request = fake_model.requests[0]
    names = offered(request)
    assert LIST in names and RESOLVE in names
    # The schemas the model receives are the two this process declares: one read, one write.
    assert schema_of(request, LIST)["required"] == ["path"]
    assert schema_of(request, RESOLVE)["required"] == ["path", "resolutions"]

    assert save_manifest({
        "mounted": sorted({LIST, RESOLVE} & names) == [LIST, RESOLVE],
        "list_requires_path": schema_of(request, LIST)["required"] == ["path"],
        "resolve_requires_resolutions": schema_of(request, RESOLVE)["required"]
        == ["path", "resolutions"],
    }) == {"mounted": True, "list_requires_path": True, "resolve_requires_resolutions": True}


def test_the_workbench_pre_mount_does_not_outlive_the_turn(start_serve, fake_model, save_manifest):
    """The focus is burn-after-read, so the toolset it mounted is too.

    A session that once revised a note must not keep paying for the schema on every later turn:
    the next ordinary turn is back to zero, and the next revise turn re-mounts from its own focus.
    """
    fake_model.script = [{"content": "好。"}, {"content": "也不用改。"}]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + MOUNT_ALL,
        env=ENV,
        files={NOTE_PATH: NOTE},
    )

    run_turn(
        server,
        "看看这篇",
        workbench={"active_note": {"path": NOTE_PATH, "open_annotations_count": 2}},
    )
    run_turn(server, "今天天气怎么样")

    first, second = fake_model.requests
    assert LIST in offered(first)
    assert LIST not in offered(second)

    assert save_manifest({
        "mounted_with_focus": LIST in offered(first),
        "dropped_next_turn": LIST not in offered(second),
    }) == {"mounted_with_focus": True, "dropped_next_turn": True}


def test_a_message_about_annotations_pre_mounts_the_tools(start_serve, fake_model, save_manifest):
    """The keyword is the registry's declaration, not a table in the agent."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + MOUNT_ALL,
        env=ENV,
        files={NOTE_PATH: NOTE},
    )

    run_turn(server, "按批注把这篇笔记改一下")

    assert LIST in offered(fake_model.requests[0])

    assert save_manifest({"mounted": LIST in offered(fake_model.requests[0])}) == {"mounted": True}


def test_a_plain_question_mounts_nothing_even_when_the_group_exists(
    start_serve, fake_model, save_manifest
):
    """No signal, no mount: a question with no annotation word is an ordinary turn."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + MOUNT_ALL,
        env=ENV,
        files={NOTE_PATH: NOTE},
    )

    run_turn(server, "这篇笔记讲了什么")

    names = offered(fake_model.requests[0])
    assert LIST not in names and RESOLVE not in names

    assert save_manifest({"mounted": sorted({LIST, RESOLVE} & names)}) == {"mounted": []}


def test_the_model_can_ask_for_the_group_and_get_it_next_step(
    start_serve, fake_model, save_manifest
):
    """The third mounting path: `ark_enable_toolset`, exactly like any other group."""
    fake_model.script = [
        tool_call("ark_enable_toolset", groups=["annotations"]),
        {"content": "好。"},
    ]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + MOUNT_ALL,
        env=ENV,
        files={NOTE_PATH: NOTE},
    )

    seen = run_turn(server, "先看看有什么工具")
    first, second = fake_model.requests
    assert LIST not in offered(first)
    assert LIST in offered(second)
    assert "annotations" in results(seen)[0]["result"]

    assert save_manifest({
        "hidden_before": LIST not in offered(first),
        "mounted_after": LIST in offered(second),
    }) == {"hidden_before": True, "mounted_after": True}


def test_an_unmounted_annotation_tool_is_refused_with_the_fix(
    start_serve, fake_model, save_manifest
):
    """A call to a tool the turn never mounted is refused, and the message says how to get it."""
    fake_model.script = [
        tool_call(LIST, call_id="call_sneak", path=NOTE_PATH),
        {"content": "好。"},
    ]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + MOUNT_ALL,
        env=ENV,
        files={NOTE_PATH: NOTE},
    )
    create_annotation(server, exact="需要删减的句子。", comment="这句是废话，删掉。")

    seen = run_turn(server, "这篇笔记讲了什么")
    receipt = results(seen)[0]["result"]
    assert "ark_enable_toolset" in receipt and "annotations" in receipt
    assert "这句是废话" not in receipt  # it never ran, so it read nothing

    assert save_manifest({
        "refused": "ark_enable_toolset" in receipt,
        "names_group": "annotations" in receipt,
        "did_not_run": "这句是废话" not in receipt,
    }) == {"refused": True, "names_group": True, "did_not_run": True}


def test_resolving_refuses_a_path_outside_the_vault_like_the_read_tool_does(
    start_serve, fake_model, save_manifest
):
    """`resolve` applies the same path guard as `list`.

    Both tools name a note, so both must refuse a path that is not a real note inside the vault.
    Without the guard, a resolution could commit an annotation envelope for `../outside.md` —
    a file the vault never contained, and one no `undo` would ever surface to the user.
    """
    fake_model.script = [
        tool_call(
            RESOLVE,
            call_id="call_escape",
            path="../outside.md",
            resolutions=[{"id": "a-1", "status": "resolved"}],
        ),
        {"content": "好。"},
    ]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + MOUNT_ALL,
        env=ENV,
        files={NOTE_PATH: NOTE},
    )
    before = git_log(server.vault)

    seen = run_turn(server, "把批注改一下")
    receipt = results(seen)[0]["result"]

    assert "Error" in receipt and "outside.md" in receipt
    assert git_log(server.vault) == before  # nothing was committed for an unreal path

    assert save_manifest({
        "refused": "Error" in receipt,
        "named_the_path": "outside.md" in receipt,
        "no_commit": git_log(server.vault) == before,
    }) == {"refused": True, "named_the_path": True, "no_commit": True}


def test_the_list_tool_shares_an_all_read_batch_with_the_outline(    start_serve, fake_model, save_manifest
):
    """A read beside another read must batch, not serialize.

    Both calls are `read`, so the step is one concurrent batch: both `ark.tool_call` frames go out
    before either result, both really ran, and the receipts settle in the order they were asked for.
    """
    fake_model.script = [
        tool_calls(
            (LIST, "call_list", {"path": NOTE_PATH}),
            ("mcp__ark-core__outline", "call_outline", {"path": NOTE_PATH}),
        ),
        {"content": "看完了。"},
    ]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + MOUNT_ALL,
        env=ENV,
        files={NOTE_PATH: NOTE},
    )
    create_annotation(server, exact="需要删减的句子。", comment="这句是废话，删掉。")

    seen = run_turn(
        server,
        "按批注改这篇",
        workbench={"active_note": {"path": NOTE_PATH, "open_annotations_count": 1}},
    )
    calls = [data["tool"] for event, data in seen if event == "ark.tool_call"]
    settled = results(seen)
    ordered = [(event, data.get("tool")) for event, data in seen
               if event in ("ark.tool_call", "ark.tool_result")]

    assert calls == [LIST, "mcp__ark-core__outline"]
    # The batch's defining shape: both call frames go out before either result. A serial step
    # would interleave call → result → call → result, which is what this asserts against.
    assert [event for event, _ in ordered[:2]] == ["ark.tool_call", "ark.tool_call"]
    assert [tool for event, tool in ordered[:2]] == [LIST, "mcp__ark-core__outline"]
    assert "需要删减的句子" in settled[0]["result"]
    assert "小节" in settled[1]["result"]
    assert all(row["ok"] for row in settled)

    assert save_manifest({
        "one_step_two_calls": calls == [LIST, "mcp__ark-core__outline"],
        "both_dispatched_before_any_result": [event for event, _ in ordered[:2]]
        == ["ark.tool_call", "ark.tool_call"],
        "list_found_the_remark": "需要删减的句子" in settled[0]["result"],
        "outline_ran": "小节" in settled[1]["result"],
    }) == {
        "one_step_two_calls": True,
        "both_dispatched_before_any_result": True,
        "list_found_the_remark": True,
        "outline_ran": True,
    }


def test_a_revise_turn_commits_note_and_statuses_together_and_undo_reopens_both(
    start_serve, fake_model, save_manifest
):
    """The whole loop, and the one snapshot that makes it reversible.

    Three observations that only hold together when the write really joined the turn's operation:
    one commit carrying both the note and the annotation file; `undo` restoring the note's bytes
    verbatim; and every remark the turn settled being `open` again afterwards.
    """
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + MOUNT_ALL,
        env=ENV,
        files={NOTE_PATH: NOTE},
    )
    drop = create_annotation(server, exact="需要删减的句子。", comment="这句是废话，删掉。")
    keep = create_annotation(
        server,
        exact="第一段，用来做引言。",
        comment="这里的年份对不对？查一下。",
        tag="verify",
        heading=None,
        line=3,
    )
    before_text = (server.vault / NOTE_PATH).read_text(encoding="utf-8")
    note_hash = hashlib.sha256(before_text.encode("utf-8")).hexdigest()
    annotation_rel = annotation_store.annotation_rel(NOTE_PATH)

    fake_model.script = [
        tool_call(LIST, call_id="call_list", path=NOTE_PATH),
        tool_call(
            "mcp__ark-core__patch",
            call_id="call_patch",
            path=NOTE_PATH,
            edits=[{"find": "## 小节\n\n需要删减的句子。\n\n", "replace": "## 小节\n\n"}],
            expected_hash=note_hash,
        ),
        tool_call(
            RESOLVE,
            call_id="call_resolve",
            path=NOTE_PATH,
            resolutions=[
                {"id": drop["id"], "status": "resolved"},
                {
                    "id": keep["id"],
                    "status": "open",
                    "agent_note": "查了库内相关笔记，没有这个年份的出处，先保留。",
                },
            ],
        ),
        {"content": "已改好 1 条，保留 1 条待确认。"},
    ]

    seen = run_turn(
        server,
        "按批注改稿",
        workbench={"active_note": {"path": NOTE_PATH, "open_annotations_count": 2}},
    )
    revision = snapshots(seen)[-1]

    # One commit for the turn, and it carries both the note and the review record, with a body
    # naming every write the operation made (the note's edit and the resolve).
    revision_files = committed_files(server.vault, revision["commit"])
    revision_message = git(server.vault, "log", "-1", "--format=%B")
    assert revision_files == {NOTE_PATH, annotation_rel}
    assert "annotations_resolve" in revision_message
    # What the panel reads back: the settled remark is gone from the open list, the kept one
    # stays with the Agent's reason attached.
    opened = list_annotations(server, path=NOTE_PATH)
    assert [item["id"] for item in opened["annotations"]] == [keep["id"]]
    assert opened["annotations"][0]["agent_note"].startswith("查了库内相关笔记")
    assert "需要删减的句子" not in (server.vault / NOTE_PATH).read_text(encoding="utf-8")

    # Undo: the note comes back byte-for-byte, and both remarks are waiting again.
    undone = call_tool(server, "undo", {"commit": revision["commit"]})
    assert not undone.is_error, undone
    assert (server.vault / NOTE_PATH).read_text(encoding="utf-8") == before_text
    reopened = list_annotations(server, path=NOTE_PATH)
    assert {item["id"] for item in reopened["annotations"]} == {drop["id"], keep["id"]}
    assert all(item["status"] == "open" for item in reopened["annotations"])

    assert save_manifest({
        "one_commit_holds_both": sorted(revision_files) == sorted({NOTE_PATH, annotation_rel}),
        "commit_names_the_resolve": "annotations_resolve" in revision_message,
        "settled_remark_gone": [i["id"] for i in opened["annotations"]] == [keep["id"]],
        "kept_has_agent_note": opened["annotations"][0]["agent_note"].startswith("查了库内相关笔记"),
        "text_after_undo_identical": (server.vault / NOTE_PATH).read_text(encoding="utf-8")
        == before_text,
        "all_open_again": all(item["status"] == "open" for item in reopened["annotations"]),
    }) == {
        "one_commit_holds_both": True,
        "commit_names_the_resolve": True,
        "settled_remark_gone": True,
        "kept_has_agent_note": True,
        "text_after_undo_identical": True,
        "all_open_again": True,
    }


def test_the_skill_body_names_the_five_steps_and_the_groups_it_needs():
    """The `revise` SOP exists, is discoverable, and tells the model the order to work in.

    A Skill that is not discovered is silently unreachable, so this checks the same parsing the
    agent does, plus the four things the body must actually say.
    """
    from pathlib import Path

    from ark_agent.skills import discover_skills, load_skill, toolsets_of

    root = Path(__file__).resolve().parents[3]
    skills = discover_skills(root, root, Path.home())
    by_name = {skill["name"]: skill for skill in skills}

    assert "revise" in by_name
    assert toolsets_of("revise", skills) == ["annotations"]
    body = load_skill("revise", skills)
    for tool in (LIST, RESOLVE, "`outline`", "`patch`"):
        assert tool in body, f"the revise SOP never mentions {tool}"
    # The order the SOP must impose: verify before editing, and resolve immediately after.
    assert body.index("`outline`") < body.index("`patch`")
    assert body.index("`patch`") < body.rindex(RESOLVE)
