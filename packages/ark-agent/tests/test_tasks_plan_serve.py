"""tasks_plan_tasks: model-planned todo tasks under the shared agent budget.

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

PLAN_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
    "[budget.agent]\nsession_tokens = {session}\ndaily_tokens = {daily}\n\n"
    '[plugins]\nenabled = ["tasks"]\n'
)

PLAN = json.dumps({"tasks": [
    {"title": "Read the M2B spec", "description": "Sections 2 and 4."},
    {"title": "Draft the review outline"},
    {"title": " Collect open questions ", "description": None},
]}, ensure_ascii=False)


def plan_call(server, goal, constraints=None):
    """The first plugin model call pays LiteLLM's cold import, so the client waits like a chat turn."""
    return mcp(server, "tasks_plan_tasks", {"goal": goal, "constraints": constraints}, timeout=60)


def test_plan_via_external_mcp_one_snapshot_then_undo(start_serve, fake_model, save_manifest):
    fake_model.content = PLAN
    server = start_serve(
        toml=PLAN_TOML.format(api_base=fake_model.api_base, session=100000, daily=100000),
        env=ENV,
        files={"Ark 工作区/tasks/keep.md": TASK},
    )
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = plan_call(server, "Prepare the M2B review", "max three steps")
        assert not result.is_error, result.content[0].text
        plan = json.loads(result.content[0].text)
        assert plan["goal"] == "Prepare the M2B review"
        assert [t["title"] for t in plan["tasks"]] == [
            "Read the M2B spec", "Draft the review outline", "Collect open questions"]
        for record in plan["tasks"]:
            assert record["status"] == "todo" and record["due_at"] is None and record["parent"] is None
            assert record["start_at"] is None  # no start window is inferred either
            assert record["tags"] is None  # no organization is inferred either
            assert record["path"].startswith("Ark 工作区/tasks/")
            note = server.vault / record["path"]
            assert note.is_file()
            text = note.read_text(encoding="utf-8")
            assert text.startswith("---\n") and f"id: {record['id']}" in text
            assert ("status: todo" in text and "due_at: null" in text
                    and "parent: null" in text)
            assert datetime.fromisoformat(record["created_at"]).utcoffset() is not None
            assert record["created_at"] in text  # the shared creation path stamps created_at
        assert plan["tasks"][0]["body"] == "Sections 2 and 4."
        assert plan["tasks"][1]["body"] == ""

        # the model saw the goal and the constraints exactly once, non-streaming
        requests = [r for r in fake_model.requests if not r.get("stream")]
        assert len(requests) == 1
        assert requests[0]["model"] == "fake-chat"  # the provider sees the configured model without the prefix
        assert requests[0]["messages"][0]["role"] == "system"
        user = requests[0]["messages"][-1]["content"]
        assert "Prepare the M2B review" in user and "max three steps" in user

        # one plugin snapshot carries exactly the planned notes; nothing else moved
        snapshots = commits(server, "plugin:tasks")
        assert len(snapshots) == 2  # the startup context snapshot, then the plan
        assert touched_files(server, snapshots[0][0]) == sorted(r["path"] for r in plan["tasks"])
        keep = (server.vault / "Ark 工作区/tasks/keep.md").read_text(encoding="utf-8")
        assert keep == TASK

        # the existing task view reads the planned tasks
        listed = http.get("/v1/plugins/tasks/tasks").json()
        assert sorted(t["id"] for t in listed["tasks"]) == sorted(
            ["task-one", *(r["id"] for r in plan["tasks"])])

        tags_keys = ["tags" in task_frontmatter(server, record) for record in plan["tasks"]]

        # undo the whole plan as one snapshot
        created_stamped = all(datetime.fromisoformat(record["created_at"]).utcoffset() is not None
                              and record["created_at"] in (server.vault / record["path"]).read_text(encoding="utf-8")
                              for record in plan["tasks"])
        undone = mcp(server, "undo", {"commit": snapshots[0][0][:8]})
        assert not undone.is_error
        assert all(not (server.vault / r["path"]).exists() for r in plan["tasks"])
        assert (server.vault / "Ark 工作区/tasks/keep.md").read_text(encoding="utf-8") == keep
        after_undo = http.get("/v1/plugins/tasks/tasks").json()

    assert save_manifest({
        "goal": plan["goal"],
        "titles": [t["title"] for t in plan["tasks"]],
        "fields": [{key: record[key] for key in ("status", "due_at", "parent", "tags")} for record in plan["tasks"]],
        "created_at_stamped": created_stamped,
        "note_shape": {"frontmatter": True, "due_at_null": "due_at: null" in text,
                       "tags_keys": tags_keys},
        "model_requests": {"non_streaming": len(requests), "model": requests[0]["model"],
                           "goal_and_constraints_in_prompt": "Prepare the M2B review" in user},
        "snapshot_count": len(commits(server, "plugin:tasks")),
        "snapshot_files_per_snapshot": [len(touched_files(server, sha)) for sha, _ in commits(server, "plugin:tasks")],
        "handwritten_task_untouched": (server.vault / "Ark 工作区/tasks/keep.md").read_text(encoding="utf-8") == keep,
        "listed_ids_after_undo": sorted(t["id"] for t in after_undo["tasks"]),
    }) == {
        "goal": "Prepare the M2B review",
        "titles": ["Read the M2B spec", "Draft the review outline", "Collect open questions"],
        "fields": [{"status": "todo", "due_at": None, "parent": None, "tags": None}] * 3,
        "created_at_stamped": True,
        "note_shape": {"frontmatter": True, "due_at_null": True, "tags_keys": [False] * 3},
        "model_requests": {"non_streaming": 1, "model": "fake-chat",
                           "goal_and_constraints_in_prompt": True},
        "snapshot_count": 2,
        "snapshot_files_per_snapshot": [3, 1],
        "handwritten_task_untouched": True,
        "listed_ids_after_undo": ["task-one"],
    }


def daily_tokens(server):
    return json.loads((server.vault / ".ark" / "agent-daily-usage.json").read_text(encoding="utf-8"))["tokens"]


def test_plan_without_chat_model_refuses_but_manual_creation_works(start_serve, fake_model, save_manifest):
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files={"Ark 工作区/tasks/keep.md": TASK})
    result = plan_call(server, "Plan something")
    assert result.is_error and "chat model" in result.content[0].text
    assert fake_model.requests == [] and daily_tokens(server) == 0

    created = mcp(server, "tasks_create_task", {"title": "Manual still works"})
    assert not created.is_error
    manual = json.loads(created.content[0].text)
    assert manual["status"] == "todo" and (server.vault / manual["path"]).is_file()
    manual_snapshots = commits(server, "plugin:tasks")
    assert len(manual_snapshots) == 2  # the startup context snapshot, then the manual create
    assert touched_files(server, manual_snapshots[0][0]) == [manual["path"]]

    assert save_manifest({
        "plan_error_mentions_chat_model": "chat model" in result.content[0].text,
        "model_requests": len(fake_model.requests),
        "daily_tokens": daily_tokens(server),
        "manual_creation": {"status": manual["status"], "file_exists": (server.vault / manual["path"]).is_file()},
        "plugin_snapshots": len(commits(server, "plugin:tasks")),
        "snapshot_files": [touched_files(server, sha) for sha, _ in commits(server, "plugin:tasks")],
    }) == {
        "plan_error_mentions_chat_model": True,
        "model_requests": 0,
        "daily_tokens": 0,
        "manual_creation": {"status": "todo", "file_exists": True},
        "plugin_snapshots": 2,
        "snapshot_files": [[manual["path"]], ["Ark 工作区/tasks/context.md"]],
    }


def test_plan_without_agent_budget_allows_planning_and_records_usage(start_serve, fake_model, save_manifest):
    fake_model.content = PLAN
    toml = '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n[plugins]\nenabled = ["tasks"]\n'
    server = start_serve(toml=toml.format(api_base=fake_model.api_base), env=ENV)

    result = plan_call(server, "Plan something")
    assert not result.is_error, result.content
    tasks = json.loads(result.content[0].text)["tasks"]
    snapshot_paths = touched_files(server, commits(server, "plugin:tasks")[0][0])

    assert save_manifest({
        "titles": [task["title"] for task in tasks],
        "model_requests": len(fake_model.requests),
        "daily_tokens": daily_tokens(server),
        "plan_snapshot_contains_task_notes": snapshot_paths == sorted(task["path"] for task in tasks),
    }) == {
        "titles": ["Read the M2B spec", "Draft the review outline", "Collect open questions"],
        "model_requests": 1,
        "daily_tokens": fake_model.tokens,
        "plan_snapshot_contains_task_notes": True,
    }


def test_plan_refuses_when_daily_budget_exhausted(start_serve, fake_model, save_manifest):
    fake_model.content = PLAN
    server = start_serve(
        toml=PLAN_TOML.format(api_base=fake_model.api_base, session=100000, daily=100),
        env=ENV,
        files={"Ark 工作区/tasks/keep.md": TASK},
    )
    first = plan_call(server, "First plan")
    assert not first.is_error and daily_tokens(server) == fake_model.tokens

    before_files, before_commits = vault_files(server), commits(server)
    second = plan_call(server, "Second plan")
    assert second.is_error and "daily token limit reached" in second.content[0].text.lower()
    assert len([r for r in fake_model.requests if not r.get("stream")]) == 1
    assert vault_files(server) == before_files and commits(server) == before_commits
    assert daily_tokens(server) == fake_model.tokens

    assert save_manifest({
        "first_plan_daily_tokens": daily_tokens(server),
        "second_error": "daily token limit reached" in second.content[0].text.lower(),
        "second_error_numbers": "100/100" in second.content[0].text,
        "model_requests": len([r for r in fake_model.requests if not r.get("stream")]),
        "second_refusal_wrote_nothing": vault_files(server) == before_files and commits(server) == before_commits,
    }) == {
        "first_plan_daily_tokens": 100,
        "second_error": True,
        "second_error_numbers": True,
        "model_requests": 1,
        "second_refusal_wrote_nothing": True,
    }


def test_plan_refuses_invalid_output_without_writes(start_serve, fake_model, save_manifest):
    server = start_serve(
        toml=PLAN_TOML.format(api_base=fake_model.api_base, session=100000, daily=100000),
        env=ENV,
        files={"Ark 工作区/tasks/keep.md": TASK},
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
        result = plan_call(server, "Same goal")
        assert result.is_error
        errors.append(result.content[0].text)
    assert all("not a valid task plan" in message for message in errors)
    # the spent model usage stays recorded even though nothing was written
    assert daily_tokens(server) == fake_model.tokens * len(bad_outputs)
    assert not (server.vault / ".ark" / "extract-usage.json").exists()
    assert vault_files(server) == before_files and commits(server) == before_commits
    listed = httpx.get(f"{server.base}/v1/plugins/tasks/tasks", headers=server.headers, timeout=30).json()
    assert [t["id"] for t in listed["tasks"]] == ["task-one"]

    assert save_manifest({
        "invalid_kinds": len(bad_outputs),
        "error_mentions_plan": all("not a valid task plan" in message for message in errors),
        "daily_tokens_after_failures": daily_tokens(server),
        "extract_usage_file_absent": not (server.vault / ".ark" / "extract-usage.json").exists(),
        "no_new_files": vault_files(server) == before_files,
        "no_new_commits": commits(server) == before_commits,
        "listed_ids": [t["id"] for t in listed["tasks"]],
    }) == {
        "invalid_kinds": 5,
        "error_mentions_plan": True,
        "daily_tokens_after_failures": 500,
        "extract_usage_file_absent": True,
        "no_new_files": True,
        "no_new_commits": True,
        "listed_ids": ["task-one"],
    }


def test_plan_timeout_reports_model_error_without_writes(start_serve, fake_model, save_manifest):
    server = start_serve(
        toml=PLAN_TOML.format(api_base=fake_model.api_base, session=100000, daily=100000),
        env=ENV + "ARK_PLUGIN_LLM_TIMEOUT_SECONDS=1\n",
        files={"Ark 工作区/tasks/keep.md": TASK},
    )
    fake_model.hang = True
    before = commits(server)  # the startup context snapshot; the model error adds nothing
    result = plan_call(server, "Plan against a hung model")
    assert result.is_error and "model error" in result.content[0].text
    assert fake_model.requests and not daily_tokens(server)
    assert commits(server) == before and vault_files(server) != []

    assert save_manifest({
        "error_mentions_model": "model error" in result.content[0].text,
        "model_request_arrived": bool(fake_model.requests),
        "daily_tokens": daily_tokens(server),
        "no_new_commits": commits(server) == before,
    }) == {
        "error_mentions_model": True,
        "model_request_arrived": True,
        "daily_tokens": 0,
        "no_new_commits": True,
    }


def test_agent_turn_plan_counts_into_chat_session(start_serve, fake_model, save_manifest):
    # streaming usage is scripted so the session numbers are exact; FakeModel reports 200 for the
    # plugin's one non-streaming call. Session budget: 10 (agent) + 200 (plugin) + 25 (agent).
    first_call = tool_call("mcp__ark-core__tasks_plan_tasks", "a1", goal="Ship the release", constraints="three steps max")
    first_call["usage"] = {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10}
    fake_model.script = [
        first_call,
        {"content": PLAN},
        {"content": "Planned.", "usage": {"prompt_tokens": 10, "completion_tokens": 15, "total_tokens": 25}},
    ]
    fake_model.tokens = 200
    server = start_serve(
        toml=PLAN_TOML.format(api_base=fake_model.api_base, session=235, daily=100000),
        env=ENV,
        files={"Ark 工作区/tasks/keep.md": TASK},
    )
    plugin_rows_before = commits(server, "plugin:tasks")  # the startup context snapshot only
    seen = turn(server, "plan-session")
    results = [d for e, d in seen if e == "ark.tool_result"]
    plan = json.loads(results[0]["result"])
    assert [t["status"] for t in plan["tasks"]] == ["todo"] * 3
    paths = sorted(t["path"] for t in plan["tasks"])

    # the turn made exactly three model calls: agent step, plugin plan, agent step
    assert [bool(r.get("stream")) for r in fake_model.requests] == [True, False, True]
    user = fake_model.requests[1]["messages"][-1]["content"]
    assert "Ship the release" in user and "three steps max" in user

    # one ark-agent snapshot carries the planned notes; the plugin never commits its own
    agent_rows = commits(server, "ark-agent")
    assert len(agent_rows) == 1 and touched_files(server, agent_rows[0][0]) == paths
    assert commits(server, "plugin:tasks") == plugin_rows_before  # the turn made no plugin snapshot

    # the plugin's 200 tokens and the agent's 25 land in one session and one day
    assert daily_tokens(server) == 235
    assert not (server.vault / ".ark" / "extract-usage.json").exists()

    # a second turn in the same session is refused before any model call
    seen_second = turn(server, "plan-session")
    errors = [d for e, d in seen_second if e == "ark.error" and d.get("code") == "budget"]
    assert len(errors) == 1
    assert "session token limit reached (235/235)" in errors[0]["message"].lower()
    assert len(fake_model.requests) == 3

    # the planned turn is undoable as one snapshot, and undo does not refund spend
    undone = mcp(server, "undo", {"commit": agent_rows[0][0][:8]})
    assert not undone.is_error
    assert all(not (server.vault / p).exists() for p in paths)
    assert daily_tokens(server) == 235

    assert save_manifest({
        "stream_flags": [bool(r.get("stream")) for r in fake_model.requests],
        "goal_and_constraints_in_plugin_prompt": "Ship the release" in user,
        "planned_statuses": [t["status"] for t in plan["tasks"]],
        "agent_snapshot_count": len(agent_rows),
        "agent_snapshot_files": len(touched_files(server, agent_rows[0][0])),
        "plugin_snapshots_in_chat": commits(server, "plugin:tasks") == plugin_rows_before,
        "daily_tokens": daily_tokens(server),
        "second_turn_budget_error": errors[0]["message"].lower(),
        "model_requests_total": len(fake_model.requests),
        "files_after_undo": len([p for p in paths if (server.vault / p).exists()]),
    }) == {
        "stream_flags": [True, False, True],
        "goal_and_constraints_in_plugin_prompt": True,
        "planned_statuses": ["todo"] * 3,
        "agent_snapshot_count": 1,
        "agent_snapshot_files": 3,
        "plugin_snapshots_in_chat": True,
        "daily_tokens": 235,
        "second_turn_budget_error": "session token limit reached (235/235)",
        "model_requests_total": 3,
        "files_after_undo": 0,
    }


def test_plan_into_readonly_data_dir_refuses_after_model_call(start_serve, fake_model, save_manifest):
    fake_model.content = PLAN
    server = start_serve(
        toml=PLAN_TOML.format(api_base=fake_model.api_base, session=100000, daily=100000)
        + 'data_dir = "raw"\n',
        env=ENV,
    )
    before = commits(server)
    result = plan_call(server, "Plan into a readonly directory")
    assert result.is_error and "read-only" in result.content[0].text
    # the model call happened and its spend stays recorded, but nothing was written
    assert len([r for r in fake_model.requests if not r.get("stream")]) == 1
    assert daily_tokens(server) == fake_model.tokens
    assert commits(server) == before and not (server.vault / "raw").exists()

    assert save_manifest({
        "error_mentions_readonly": "read-only" in result.content[0].text,
        "model_requests": len([r for r in fake_model.requests if not r.get("stream")]),
        "daily_tokens": daily_tokens(server),
        "no_commits": commits(server) == before,
        "no_raw_dir": not (server.vault / "raw").exists(),
    }) == {
        "error_mentions_readonly": True,
        "model_requests": 1,
        "daily_tokens": 100,
        "no_commits": True,
        "no_raw_dir": True,
    }


def test_standalone_requests_own_session_scopes_shared_daily(start_serve, fake_model, save_manifest):
    fake_model.content = PLAN
    server = start_serve(
        toml=PLAN_TOML.format(api_base=fake_model.api_base, session=100, daily=100000),
        env=ENV,
        files={"Ark 工作区/tasks/keep.md": TASK},
    )
    # each standalone request counts as its own session scope: a shared scope would refuse the
    # second request at the 100-token session limit before it reached the model
    first = plan_call(server, "Same goal")
    second = plan_call(server, "Same goal")
    assert not first.is_error and not second.is_error
    ids_first = [t["id"] for t in json.loads(first.content[0].text)["tasks"]]
    ids_second = [t["id"] for t in json.loads(second.content[0].text)["tasks"]]
    assert not set(ids_first) & set(ids_second)

    # two explicit requests are two operations: two plan snapshots plus the startup context
    snapshots = commits(server, "plugin:tasks")
    assert len(snapshots) == 3
    assert [len(touched_files(server, sha)) for sha, _ in snapshots] == [3, 3, 1]

    # the daily agent budget is shared across the two requests
    assert daily_tokens(server) == 200

    assert save_manifest({
        "both_requests_ok": not first.is_error and not second.is_error,
        "disjoint_ids": not set(ids_first) & set(ids_second),
        "snapshot_count": len(snapshots),
        "files_per_snapshot": [len(touched_files(server, sha)) for sha, _ in snapshots],
        "daily_tokens": daily_tokens(server),
    }) == {
        "both_requests_ok": True,
        "disjoint_ids": True,
        "snapshot_count": 3,
        "files_per_snapshot": [3, 3, 1],
        "daily_tokens": 200,
    }
