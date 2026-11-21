"""tasks_split_task: model-split child tasks under one existing parent.

All scenarios run a real `ark serve`; the only doubled boundary is the chat model
(FakeModel). Snapshots, usage and undo are observed through public entries: MCP
tools, plugin HTTP, plain git and the vault's `.ark` usage file.
"""

import json
from datetime import datetime

import httpx
from test_confirmation import ENV, tool_call
from test_operation_isolation_serve import mcp, turn
from test_tasks_create_serve import TASK, commits, task_frontmatter, touched_files, vault_files

SPLIT_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
    "[budget.agent]\nsession_tokens = {session}\ndaily_tokens = {daily}\n\n"
    '[plugins]\nenabled = ["tasks"]\n'
)

PARENT_TASK = """---
id: parent-one
title: Ship the M2B review
status: doing
due_at: '2099-01-07T09:00:00+08:00'
parent: null
---
Break the review into steps.
"""

EXISTING_CHILD = """---
id: child-existing
title: Existing child
status: todo
due_at: null
parent: parent-one
---
Already there.
"""

SPLIT = json.dumps({"tasks": [
    {"title": " Collect review feedback ", "description": "Ask two readers."},
    {"title": "Draft the summary"},
]}, ensure_ascii=False)


def split_call(server, task_id, requirements=None):
    """The first plugin model call pays LiteLLM's cold import, so the client waits like a chat turn."""
    return mcp(server, "tasks_split_task", {"task_id": task_id, "requirements": requirements}, timeout=60)


def test_split_via_external_mcp_one_snapshot_then_undo(start_serve, fake_model, save_manifest):
    fake_model.content = SPLIT
    server = start_serve(
        toml=SPLIT_TOML.format(api_base=fake_model.api_base, session=100000, daily=100000),
        env=ENV,
        files={"Ark 工作区/tasks/parent.md": PARENT_TASK, "Ark 工作区/tasks/child-existing.md": EXISTING_CHILD},
    )
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = split_call(server, "parent-one", "three concrete steps, finish by Friday")
        assert not result.is_error, result.content[0].text
        split = json.loads(result.content[0].text)
        assert split["parent"]["id"] == "parent-one"
        assert split["parent"]["title"] == "Ship the M2B review"
        assert split["parent"]["status"] == "doing"  # the parent is never marked done
        assert split["parent"]["due_at"] == "2099-01-07T09:00:00+08:00"
        assert split["parent"]["body"] == "Break the review into steps.\n"
        assert [t["title"] for t in split["tasks"]] == ["Collect review feedback", "Draft the summary"]
        for record in split["tasks"]:
            assert record["status"] == "todo" and record["due_at"] is None  # no deadline is inferred
            assert record["start_at"] is None  # no start window is inferred either
            assert record["tags"] is None  # no organization is inferred either
            assert record["parent"] == "parent-one"
            assert record["id"] not in ("parent-one", "child-existing")
            assert record["path"].startswith("Ark 工作区/tasks/")
            note = server.vault / record["path"]
            assert note.is_file()
            text = note.read_text(encoding="utf-8")
            assert text.startswith("---\n") and f"id: {record['id']}" in text
            assert ("status: todo" in text and "due_at: null" in text
                    and "parent: parent-one" in text)
            assert datetime.fromisoformat(record["created_at"]).utcoffset() is not None
            assert record["created_at"] in text  # the shared creation path stamps created_at
        assert split["tasks"][0]["body"] == "Ask two readers."
        assert split["tasks"][1]["body"] == ""

        # the parent note and its existing child are byte-identical: nothing was overwritten
        parent_path = "Ark 工作区/tasks/parent.md"
        assert (server.vault / parent_path).read_text(encoding="utf-8") == PARENT_TASK
        assert (server.vault / "Ark 工作区/tasks/child-existing.md").read_text(encoding="utf-8") == EXISTING_CHILD

        # the model saw the parent task and the requirements exactly once, non-streaming
        requests = [r for r in fake_model.requests if not r.get("stream")]
        assert len(requests) == 1
        assert requests[0]["messages"][0]["role"] == "system"
        user = requests[0]["messages"][-1]["content"]
        assert "Ship the M2B review" in user and "Break the review into steps." in user
        assert "three concrete steps, finish by Friday" in user

        # one plugin snapshot carries exactly the new child notes; nothing else moved
        snapshots = commits(server, "plugin:tasks")
        assert len(snapshots) == 2  # the startup context snapshot, then the split
        assert touched_files(server, snapshots[0][0]) == sorted(r["path"] for r in split["tasks"])

        # the existing task view reads the parent-child relations
        listed = http.get("/v1/plugins/tasks/tasks").json()
        children = {t["id"]: t for t in listed["tasks"]}
        assert set(children) == {"parent-one", "child-existing", *(r["id"] for r in split["tasks"])}
        assert children["parent-one"]["parent"] is None
        for record in split["tasks"]:
            assert children[record["id"]]["parent"] == "parent-one"

        # undo the whole split as one snapshot
        tags_keys = ["tags" in task_frontmatter(server, child) for child in split["tasks"]]
        created_stamped = all(datetime.fromisoformat(record["created_at"]).utcoffset() is not None
                              and record["created_at"] in (server.vault / record["path"]).read_text(encoding="utf-8")
                              for record in split["tasks"])
        undone = mcp(server, "undo", {"commit": snapshots[0][0][:8]})
        assert not undone.is_error
        assert all(not (server.vault / r["path"]).exists() for r in split["tasks"])
        assert (server.vault / parent_path).read_text(encoding="utf-8") == PARENT_TASK
        assert (server.vault / "Ark 工作区/tasks/child-existing.md").read_text(encoding="utf-8") == EXISTING_CHILD
        after_undo = http.get("/v1/plugins/tasks/tasks").json()

    assert save_manifest({
        "parent_fields": {key: split["parent"][key] for key in ("id", "status", "parent")},
        "child_titles": [t["title"] for t in split["tasks"]],
        "child_fields": [{key: record[key] for key in ("status", "due_at", "parent", "tags")}
                         for record in split["tasks"]],
        "child_tags_keys": tags_keys,
        "created_at_stamped": created_stamped,
        "parent_note_untouched": (server.vault / parent_path).read_text(encoding="utf-8") == PARENT_TASK,
        "existing_child_untouched":
            (server.vault / "Ark 工作区/tasks/child-existing.md").read_text(encoding="utf-8") == EXISTING_CHILD,
        "model_requests": {"non_streaming": len(requests),
                           "parent_and_requirements_in_prompt": "three concrete steps" in user},
        "snapshot_count": len(commits(server, "plugin:tasks")),
        "snapshot_files_per_snapshot": [len(touched_files(server, sha)) for sha, _ in commits(server, "plugin:tasks")],
        "child_files_after_undo": len([r for r in split["tasks"] if (server.vault / r["path"]).exists()]),
        "listed_ids_after_undo": sorted(t["id"] for t in after_undo["tasks"]),
    }) == {
        "parent_fields": {"id": "parent-one", "status": "doing", "parent": None},
        "child_titles": ["Collect review feedback", "Draft the summary"],
        "child_fields": [{"status": "todo", "due_at": None, "parent": "parent-one", "tags": None}] * 2,
        "child_tags_keys": [False] * 2,
        "created_at_stamped": True,
        "parent_note_untouched": True,
        "existing_child_untouched": True,
        "model_requests": {"non_streaming": 1, "parent_and_requirements_in_prompt": True},
        "snapshot_count": 2,
        "snapshot_files_per_snapshot": [2, 1],
        "child_files_after_undo": 0,
        "listed_ids_after_undo": ["child-existing", "parent-one"],
    }


def daily_tokens(server):
    return json.loads((server.vault / ".ark" / "agent-daily-usage.json").read_text(encoding="utf-8"))["tokens"]


def test_split_refuses_unknown_parent_without_model_call(start_serve, fake_model, save_manifest):
    """An unknown or invalid parent is refused before the model is called; nothing is written."""
    server = start_serve(
        toml=SPLIT_TOML.format(api_base=fake_model.api_base, session=100000, daily=100000),
        env=ENV,
        files={"Ark 工作区/tasks/parent.md": PARENT_TASK,
               "Ark 工作区/tasks/ghost.md": TASK.replace("task-one", "ghost").replace("status: doing", "status: waiting")},
    )
    before_files, before_commits = vault_files(server), commits(server)
    errors = {}
    for label, call in (("missing", lambda: split_call(server, "no-such-task")),
                        ("invalid", lambda: split_call(server, "ghost")),
                        ("blank", lambda: split_call(server, "   ")),
                        ("non_text", lambda: split_call(server, 42))):
        result = call()
        assert result.is_error
        errors[label] = result.content[0].text
    assert "task does not exist: no-such-task" in errors["missing"]
    assert "task does not exist: ghost" in errors["invalid"]
    # a blank id is refused by the split contract; a non-text id is refused by the tool's typed
    # signature (pydantic validation runs before the contract, like every typed tool argument)
    assert "task_id must be a task ID" in errors["blank"]
    assert "task_id" in errors["non_text"]
    assert fake_model.requests == [] and daily_tokens(server) == 0
    assert vault_files(server) == before_files and commits(server) == before_commits

    assert save_manifest({
        "errors": {label: ("does not exist" in message or "task ID" in message or "task_id" in message)
                   for label, message in errors.items()},
        "model_requests": len(fake_model.requests),
        "daily_tokens": daily_tokens(server),
        "no_new_files": vault_files(server) == before_files,
        "no_new_commits": commits(server) == before_commits,
    }) == {
        "errors": {"missing": True, "invalid": True, "blank": True, "non_text": True},
        "model_requests": 0,
        "daily_tokens": 0,
        "no_new_files": True,
        "no_new_commits": True,
    }


def test_split_refuses_invalid_output_without_writes(start_serve, fake_model, save_manifest):
    server = start_serve(
        toml=SPLIT_TOML.format(api_base=fake_model.api_base, session=100000, daily=100000),
        env=ENV,
        files={"Ark 工作区/tasks/parent.md": PARENT_TASK},
    )
    before_files, before_commits = vault_files(server), commits(server)
    bad_outputs = [
        "not json at all",
        '{"tasks": []}',
        '{"tasks": [{"description": "no title here"}]}',
        '{"tasks": [{"title": "   "}]}',
        '{"tasks": [{"title": "ok"}, "not a mapping"]}',
    ]
    errors = []
    for output in bad_outputs:
        fake_model.content = output
        result = split_call(server, "parent-one")
        assert result.is_error
        errors.append(result.content[0].text)
    assert all("not a valid task split" in message for message in errors)
    # the spent model usage stays recorded even though nothing was written
    assert daily_tokens(server) == fake_model.tokens * len(bad_outputs)
    assert not (server.vault / ".ark" / "extract-usage.json").exists()
    assert vault_files(server) == before_files and commits(server) == before_commits

    assert save_manifest({
        "invalid_kinds": len(bad_outputs),
        "error_mentions_split": all("not a valid task split" in message for message in errors),
        "daily_tokens_after_failures": daily_tokens(server),
        "extract_usage_file_absent": not (server.vault / ".ark" / "extract-usage.json").exists(),
        "no_new_files": vault_files(server) == before_files,
        "no_new_commits": commits(server) == before_commits,
    }) == {
        "invalid_kinds": 5,
        "error_mentions_split": True,
        "daily_tokens_after_failures": 500,
        "extract_usage_file_absent": True,
        "no_new_files": True,
        "no_new_commits": True,
    }


def test_split_without_chat_model_refuses_but_manual_edit_works(start_serve, fake_model, save_manifest):
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         files={"Ark 工作区/tasks/parent.md": PARENT_TASK})
    result = split_call(server, "parent-one")
    assert result.is_error and "chat model" in result.content[0].text
    assert fake_model.requests == [] and daily_tokens(server) == 0

    # manual task editing on the same service is unaffected
    patched = httpx.patch(f"{server.base}/v1/plugins/tasks/tasks", headers=server.headers,
                          json={"id": "parent-one", "status": "done"}, timeout=30)
    assert patched.status_code == 200
    assert patched.json()["status"] == "done"
    manual_snapshots = commits(server, "plugin:tasks")
    assert len(manual_snapshots) == 2  # the startup context snapshot, then the manual patch
    assert touched_files(server, manual_snapshots[0][0]) == ["Ark 工作区/tasks/parent.md"]

    assert save_manifest({
        "split_error_mentions_chat_model": "chat model" in result.content[0].text,
        "model_requests": len(fake_model.requests),
        "manual_edit": {"status": patched.json()["status"],
                        "snapshots": len(manual_snapshots),
                        "snapshot_files": touched_files(server, manual_snapshots[0][0])},
    }) == {
        "split_error_mentions_chat_model": True,
        "model_requests": 0,
        "manual_edit": {"status": "done", "snapshots": 2,
                        "snapshot_files": ["Ark 工作区/tasks/parent.md"]},
    }


def test_split_refuses_when_daily_budget_exhausted(start_serve, fake_model, save_manifest):
    fake_model.content = SPLIT
    server = start_serve(
        toml=SPLIT_TOML.format(api_base=fake_model.api_base, session=100000, daily=100),
        env=ENV,
        files={"Ark 工作区/tasks/parent.md": PARENT_TASK},
    )
    first = split_call(server, "parent-one")
    assert not first.is_error and daily_tokens(server) == fake_model.tokens

    before_files, before_commits = vault_files(server), commits(server)
    second = split_call(server, "parent-one")
    assert second.is_error and "daily token limit reached" in second.content[0].text.lower()
    assert len([r for r in fake_model.requests if not r.get("stream")]) == 1
    assert vault_files(server) == before_files and commits(server) == before_commits
    assert daily_tokens(server) == fake_model.tokens

    assert save_manifest({
        "first_split_daily_tokens": daily_tokens(server),
        "second_error": "daily token limit reached" in second.content[0].text.lower(),
        "second_error_numbers": "100/100" in second.content[0].text,
        "model_requests": len([r for r in fake_model.requests if not r.get("stream")]),
        "second_refusal_wrote_nothing": vault_files(server) == before_files and commits(server) == before_commits,
    }) == {
        "first_split_daily_tokens": 100,
        "second_error": True,
        "second_error_numbers": True,
        "model_requests": 1,
        "second_refusal_wrote_nothing": True,
    }


def test_agent_turn_split_joins_one_ark_agent_snapshot(start_serve, fake_model, save_manifest):
    """A split inside a chat turn joins the turn's single ark-agent snapshot."""
    first_call = tool_call("mcp__ark-core__tasks_split_task", "a1", task_id="parent-one", requirements="two steps")
    # streamed replies carry explicit usage; without it LiteLLM estimates the spend itself
    first_call["usage"] = {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10}
    fake_model.script = [
        first_call,
        {"content": SPLIT},
        {"content": "Split done.", "usage": {"prompt_tokens": 10, "completion_tokens": 15, "total_tokens": 25}},
    ]
    fake_model.tokens = 200
    server = start_serve(
        toml=SPLIT_TOML.format(api_base=fake_model.api_base, session=100000, daily=100000),
        env=ENV,
        files={"Ark 工作区/tasks/parent.md": PARENT_TASK},
    )
    plugin_rows_before = commits(server, "plugin:tasks")  # the startup context snapshot only
    seen = turn(server, "split-chat")
    results = [d for e, d in seen if e == "ark.tool_result"]
    split = json.loads(results[0]["result"])
    assert [t["parent"] for t in split["tasks"]] == ["parent-one"] * 2
    paths = sorted(t["path"] for t in split["tasks"])

    # the turn made exactly three model calls: agent step, plugin split, agent step
    assert [bool(r.get("stream")) for r in fake_model.requests] == [True, False, True]
    user = fake_model.requests[1]["messages"][-1]["content"]
    assert "Ship the M2B review" in user and "two steps" in user

    # one ark-agent snapshot carries the child notes; the plugin never commits its own
    agent_rows = commits(server, "ark-agent")
    assert len(agent_rows) == 1 and touched_files(server, agent_rows[0][0]) == paths
    assert commits(server, "plugin:tasks") == plugin_rows_before  # the turn made no plugin snapshot
    # the turn's three model calls: 10 (agent step) + 200 (plugin) + 25 (agent step)
    assert daily_tokens(server) == 235

    # the split turn is undoable as one snapshot, and undo does not refund spend
    undone = mcp(server, "undo", {"commit": agent_rows[0][0][:8]})
    assert not undone.is_error
    assert all(not (server.vault / p).exists() for p in paths)
    assert (server.vault / "Ark 工作区/tasks/parent.md").read_text(encoding="utf-8") == PARENT_TASK
    assert daily_tokens(server) == 235  # undo does not refund spend

    assert save_manifest({
        "stream_flags": [bool(r.get("stream")) for r in fake_model.requests],
        "parent_and_requirements_in_plugin_prompt": "two steps" in user,
        "child_parents": [t["parent"] for t in split["tasks"]],
        "agent_snapshot_count": len(agent_rows),
        "agent_snapshot_files": len(touched_files(server, agent_rows[0][0])),
        "plugin_snapshots_in_chat": commits(server, "plugin:tasks") == plugin_rows_before,
        "daily_tokens": daily_tokens(server),
        "child_files_after_undo": len([p for p in paths if (server.vault / p).exists()]),
    }) == {
        "stream_flags": [True, False, True],
        "parent_and_requirements_in_plugin_prompt": True,
        "child_parents": ["parent-one", "parent-one"],
        "agent_snapshot_count": 1,
        "agent_snapshot_files": 2,
        "plugin_snapshots_in_chat": True,
        "daily_tokens": 235,
        "child_files_after_undo": 0,
    }


def test_split_twice_creates_new_operation_keeps_existing_children(start_serve, fake_model, save_manifest):
    """Splitting again is a new operation: new children, old children untouched, no dedup."""
    fake_model.content = SPLIT
    server = start_serve(
        toml=SPLIT_TOML.format(api_base=fake_model.api_base, session=100000, daily=100000),
        env=ENV,
        files={"Ark 工作区/tasks/parent.md": PARENT_TASK},
    )
    first = split_call(server, "parent-one")
    second = split_call(server, "parent-one")
    assert not first.is_error and not second.is_error
    ids_first = [t["id"] for t in json.loads(first.content[0].text)["tasks"]]
    ids_second = [t["id"] for t in json.loads(second.content[0].text)["tasks"]]
    assert not set(ids_first) & set(ids_second)

    # two explicit requests are two operations: two snapshots, no semantic dedup
    snapshots = commits(server, "plugin:tasks")
    assert len(snapshots) == 3  # the startup context snapshot, then the two splits
    assert [len(touched_files(server, sha)) for sha, _ in snapshots] == [2, 2, 1]

    # the first split's children and the parent are exactly as the first request left them
    for task_id in ids_first:
        note = next(p for p in vault_files(server) if f"id: {task_id}" in (server.vault / p).read_text(encoding="utf-8"))
        first_text = (server.vault / note).read_text(encoding="utf-8")
        assert "parent: parent-one" in first_text and "status: todo" in first_text
    assert (server.vault / "Ark 工作区/tasks/parent.md").read_text(encoding="utf-8") == PARENT_TASK

    assert save_manifest({
        "both_requests_ok": not first.is_error and not second.is_error,
        "disjoint_ids": not set(ids_first) & set(ids_second),
        "snapshot_count": len(snapshots),
        "files_per_snapshot": [len(touched_files(server, sha)) for sha, _ in snapshots],
        "daily_tokens": daily_tokens(server),
        "parent_note_untouched": (server.vault / "Ark 工作区/tasks/parent.md").read_text(encoding="utf-8") == PARENT_TASK,
    }) == {
        "both_requests_ok": True,
        "disjoint_ids": True,
        "snapshot_count": 3,
        "files_per_snapshot": [2, 2, 1],
        "daily_tokens": 200,
        "parent_note_untouched": True,
    }
