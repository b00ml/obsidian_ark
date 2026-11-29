"""M2B ticket-12 acceptance: one real `ark serve` walks the whole delivered flow.

Create -> board edits (reschedule / parent / status) -> reminder to the test receiver ->
downtime across the deadline -> restart delivers the missed reminder exactly once ->
external MCP asks for today's tasks -> disable the plugin and check that chat, history,
memory and the base panels keep working while plugin tools, routes, schedule and context
injection are gone and the task notes survive.

The main flow itself is the deterministic no-model path (chat is mounted only with a
configured model, so without one `/v1/models` answers the documented 404); after the
disable restart a chat model (the OpenAI-compatible FakeModel, the approved model
boundary) is configured and one real SSE chat turn proves the base panels came back.
The other doubled boundaries are the documented clock seam (ARK_CLOCK_BASE rebased per
boot via the vault `.env`, docs/testing.md) and the Obsidian receiver (the test receiver
that follows the public receiving protocol: poll, deduplicate by id, confirm by id).
An advanceable controller drives the in-process runtime through the production
`Scheduler(clock=..., sleep=...)` seam; the CLI path and real process assembly are unchanged.
"""

import json
import subprocess
from datetime import datetime, timedelta, timezone

import httpx
from test_operation_isolation_serve import mcp
from test_offline_recovery_serve import scan_commits
from test_reminders_serve import wait_for_served
from test_restart_catchup_serve import rebase_clock
from test_tasks_create_serve import commits, touched_files
from virtual_clock import VirtualClock, settle

TASKS_DIR = "Ark 工作区/tasks"
CHAT_MODEL = ('\n[model]\nchat = "openai/fake"\nchat_api_base = "{api_base}"\n'
              '\n[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 1000000\n')


def progress_commits(server):
    """Commits whose only touched file is this plugin's scheduler.md: the pure
    handled-through saves the catch-up-enabled minute scan writes once per completed run."""
    out = subprocess.check_output(
        ["git", "-c", "core.quotepath=off", "log", "--format=%H%x09%s", "--name-only"],
        cwd=server.vault, text=True, encoding="utf-8")
    rows = []
    for line in out.splitlines():
        sha, tab, subject = line.partition("\t")
        if tab and len(sha) == 40:
            rows.append((sha, subject, []))
        elif rows and line:
            rows[-1][2].append(line)
    return [(sha, subject) for sha, subject, files in rows
            if files == [f"{TASKS_DIR}/scheduler.md"]]


def today_records(server):
    result = mcp(server, "tasks_today", {})
    assert not result.is_error, result.content
    data = json.loads(result.content[0].text)
    return {name: sorted(record["id"] for record in data[name]) for name in ("today", "overdue")}


def chat_turn(http, text):
    """One real SSE chat turn; the assistant content chunks are returned joined."""
    chunks = []
    with http.stream("POST", "/v1/chat/completions", json={
            "model": "openai/fake",
            "messages": [{"role": "user", "content": text}],
            "stream": True}) as response:
        status = response.status_code
        for line in response.iter_lines():
            line = line.decode("utf-8") if isinstance(line, bytes) else line
            if line.startswith("data: ") and line != "data: [DONE]":
                data = json.loads(line[6:])
                content = data.get("choices", [{}])[0].get("delta", {}).get("content")
                if content:
                    chunks.append(content)
    return status, "".join(chunks)


def test_zero_plugins_leave_core_agent_and_chat_whole(start_serve, fake_model, save_manifest):
    """No [plugins] section at all: Core, the agent panels and MCP keep working - one real
    chat turn included - and tasks stays discovered-but-disabled with no capabilities."""
    server = start_serve(toml=CHAT_MODEL.format(api_base=fake_model.api_base))
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        models = http.get("/v1/models")
        chat_status, chat_text = chat_turn(http, "零插件下的一轮对话")
        sessions = http.get("/v1/sessions")
        catalog = http.get("/v1/plugins")
        plugin_tool = mcp(server, "tasks_list_tasks", {})
        resume = mcp(server, "resume", {})
        resume_json = json.loads(resume.content[0].text)
        search = mcp(server, "search", {"query": "note"})
        states = {entry["name"]: entry["state"] for entry in catalog.json()["plugins"]}
        model_ids = [item["id"] for item in models.json()["data"]]

    assert save_manifest({
        "models_status": models.status_code,
        "model_ids": model_ids,
        "chat_turn_after_boot": [chat_status, chat_text],
        "sessions_status": sessions.status_code,
        "tasks_state_without_config": states.get("tasks"),
        "tasks_tool_absent": plugin_tool.is_error and "Unknown tool" in plugin_tool.content[0].text,
        "resume_still_works": not resume.is_error,
        "resume_plugins_empty": resume_json["plugins"],
        "core_search_works": not search.is_error,
    }) == {
        "models_status": 200,
        "model_ids": ["openai/fake"],
        "chat_turn_after_boot": [200, "fake response"],
        "sessions_status": 200,
        "tasks_state_without_config": "disabled",
        "tasks_tool_absent": True,
        "resume_still_works": True,
        "resume_plugins_empty": [],
        "core_search_works": True,
    }


def test_full_flow_board_reminders_catchup_today_then_disable(start_serve, fake_model, save_manifest):
    base = (datetime.now(timezone.utc).replace(microsecond=0)
            + timedelta(seconds=20)).replace(second=0) + timedelta(seconds=20)
    first_due = base + timedelta(seconds=120)       # rescheduled away before it fires
    due = base + timedelta(seconds=150)             # the reschedule's new deadline
    down_due = base + timedelta(seconds=200)        # passes during the downtime
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', clock=clock)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        snapshots_at_boot = commits(server, "plugin:tasks")

        # create through the plugin HTTP entry the board itself uses
        created = http.post("/v1/plugins/tasks/tasks", json={
            "title": "写验收报告", "due_at": first_due.isoformat(), "description": "汇总本票证据"})
        assert created.status_code == 200, created.text
        report = created.json()
        assert report["status"] == "todo" and report["parent"] is None

        parent_created = http.post("/v1/plugins/tasks/tasks", json={"title": "M2B 收官"})
        assert parent_created.status_code == 200, parent_created.text
        parent = parent_created.json()

        demo_created = http.post("/v1/plugins/tasks/tasks", json={"title": "准备演示材料"})
        assert demo_created.status_code == 200, demo_created.text
        demo = demo_created.json()
        assert demo["due_at"] is None

        down_created = http.post("/v1/plugins/tasks/tasks", json={
            "title": "停服补发任务", "due_at": down_due.isoformat()})
        assert down_created.status_code == 200, down_created.text
        downtask = down_created.json()

        # the create's operation is the one snapshot that touches the new note
        after_create = commits(server, "plugin:tasks")
        create_sha = next(sha for sha, _ in after_create
                          if report["path"] in touched_files(server, sha))
        create_files = touched_files(server, create_sha)

        # board edits: reschedule, parent link, status - each PATCH answers the saved file
        rescheduled = http.patch("/v1/plugins/tasks/tasks",
                                 json={"id": report["id"], "due_at": due.isoformat()})
        assert rescheduled.status_code == 200, rescheduled.text
        assert rescheduled.json()["due_at"] == due.isoformat()
        linked = http.patch("/v1/plugins/tasks/tasks",
                            json={"id": report["id"], "parent": parent["id"]})
        assert linked.status_code == 200 and linked.json()["parent"] == parent["id"]
        moved = http.patch("/v1/plugins/tasks/tasks",
                           json={"id": parent["id"], "status": "doing"})
        assert moved.status_code == 200 and moved.json()["status"] == "doing"

        # the reschedule replaced the reminder: only the new deadline is served, once
        report_reminder = f"{report['id']}@{due.isoformat()}"
        clock.wait_for_sleepers()  # scheduler armed before deterministic time begins moving
        clock.advance_to(base + timedelta(seconds=160))
        settle()
        records = wait_for_served(server, http, [report_reminder], 60)
        served_first = sorted(record["id"] for record in records)
        assert http.post("/v1/plugins/tasks/notifications",
                         json={"id": report_reminder}).status_code == 200

        # external MCP sees the same files: the today split and the full listing agree
        today_before = today_records(server)
        listing = json.loads(mcp(server, "tasks_list_tasks", {}).content[0].text)
        listed = {record["id"]: record for record in listing["tasks"]}

        # stop across both remaining dues; the confirmed report must not re-deliver
        # A small pre-stop advance makes the graceful exit settlement observably distinct
        # from the previous handled moment without crossing the downtime task's due boundary.
        clock.advance(seconds=30)
        settle()
        rebase_clock(server, base + timedelta(minutes=4, seconds=10))
        server.restart()
        downtask_reminder = f"{downtask['id']}@{down_due.isoformat()}"
        catchup = wait_for_served(server, http, [downtask_reminder], 60)
        catchup_ids = sorted(record["id"] for record in catchup)
        # the throttled contract (ticket ui-04): a quiet catch-up run saves no progress -
        # the cursor lags the window by design (pure-progress commits stay at the one
        # boot-1 anchor, asserted below), the deliveries above are the user-visible
        # behavior, and a later restart re-runs the still-fresh window once, idempotently
        schedule_note = mcp(server, "read", {"path": f"{TASKS_DIR}/scheduler.md"})
        handled = (datetime.fromisoformat(schedule_note.content[0].text.split('"')[1])
                   if not schedule_note.is_error else None)
        assert http.post("/v1/plugins/tasks/notifications",
                         json={"id": downtask_reminder}).status_code == 200
        today_after = today_records(server)

        # disable: the plugin's tools, routes, schedule and context injection go away;
        # a chat model comes back so the base panels and one real turn prove the core
        config = server.vault / "ark.toml"
        enabled = config.read_text(encoding="utf-8")
        config.write_text(enabled.replace('enabled = ["tasks"]', "enabled = []")
                          + CHAT_MODEL.format(api_base=fake_model.api_base), encoding="utf-8")
        scans_before_disable = scan_commits(server)
        clock.advance(seconds=30)
        settle()
        rebase_clock(server, base + timedelta(minutes=7, seconds=10))
        server.restart()
        clock.advance(seconds=130)  # two scan boundaries pass while nothing may run
        settle()
        scans_after_disable = scan_commits(server)

        gone_route = http.get("/v1/plugins/tasks/tasks")
        gone_tool = mcp(server, "tasks_list_tasks", {})
        resume = mcp(server, "resume", {})
        resume_json = json.loads(resume.content[0].text)
        history = mcp(server, "history", {"source": "plugin:tasks"})
        note = mcp(server, "read", {"path": report["path"]})
        search = mcp(server, "search", {"query": "验收报告"})
        models = http.get("/v1/models")
        chat_status, chat_text = chat_turn(http, "停用插件后的一轮对话")
        sessions = http.get("/v1/sessions")
        catalog = http.get("/v1/plugins")
        states = {entry["name"]: entry["state"] for entry in catalog.json()["plugins"]}

    observed = save_manifest({
        "created_default_todo": [report["status"], report["parent"]],
        "create_snapshot_files": create_files,
        "no_chat_snapshots_in_the_flow": commits(server, "ark-agent") == [],
        "snapshots_grew_with_each_request": len(after_create) > len(snapshots_at_boot),
        "reschedule_replaced_reminder": served_first,
        "rescheduled_deadline_id": report_reminder,
        "today_before_downtime": today_before,
        "listing_agrees_with_board": [listed[report["id"]]["parent"],
                                      listed[parent["id"]]["status"],
                                      listed[report["id"]]["due_at"] == due.isoformat()],
        "catchup_delivered_only_the_unconfirmed_due": catchup_ids,
        "confirmed_report_not_resent": report_reminder not in catchup_ids,
        "cursor_note_readable": handled is not None,
        "today_after_downtime": today_after,
        "disabled_route_gone": gone_route.status_code,
        "disabled_tool_gone": gone_tool.is_error and "Unknown tool" in gone_tool.content[0].text,
        "disabled_context_not_injected": resume_json["plugins"],
        "plugin_history_still_listed": not history.is_error,
        "task_note_preserved": (not note.is_error and report["id"] in note.content[0].text
                                and "写验收报告" in note.content[0].text),
        "task_note_still_searchable": not search.is_error and bool(search.content[0].text.strip()),
        "base_models_panel": models.status_code,
        "chat_turn_after_disable": [chat_status, chat_text],
        "base_sessions_panel": sessions.status_code,
        "disabled_state": states.get("tasks"),
        "scans_stopped_while_disabled": len(scans_after_disable) - len(scans_before_disable),
        "pure_progress_commits_of_the_minute_scan": len(progress_commits(server)),
    })
    # the throttled save contract (ticket ui-04) removed the per-minute handled-through
    # noise (about 1440 pure scheduler.md commits a day before it): across this whole
    # scenario the pure progress commits are boot 1's registration anchor plus each
    # restart's graceful exit settle (the dying service records its exit moment even over
    # quiet minutes) - the catch-up runs settle inside their work snapshots and the quiet
    # minutes themselves write nothing
    noise = observed.pop("pure_progress_commits_of_the_minute_scan")
    assert noise == 3, noise
    assert observed == {
        "created_default_todo": ["todo", None],
        "create_snapshot_files": sorted([report["path"], f"{TASKS_DIR}/context.md"]),
        "no_chat_snapshots_in_the_flow": True,
        "snapshots_grew_with_each_request": True,
        "reschedule_replaced_reminder": [report_reminder],
        "rescheduled_deadline_id": report_reminder,
        "today_before_downtime": {"today": [downtask["id"]], "overdue": [report["id"]]},
        "listing_agrees_with_board": [parent["id"], "doing", True],
        "catchup_delivered_only_the_unconfirmed_due": [downtask_reminder],
        "confirmed_report_not_resent": True,
        "cursor_note_readable": True,
        "today_after_downtime": {"today": [],
                                 "overdue": sorted([report["id"], downtask["id"]])},
        "disabled_route_gone": 404,
        "disabled_tool_gone": True,
        "disabled_context_not_injected": [],
        "plugin_history_still_listed": True,
        "task_note_preserved": True,
        "task_note_still_searchable": True,
        "base_models_panel": 200,
        "chat_turn_after_disable": [200, "fake response"],
        "base_sessions_panel": 200,
        "disabled_state": "disabled",
        "scans_stopped_while_disabled": 0,
    }
