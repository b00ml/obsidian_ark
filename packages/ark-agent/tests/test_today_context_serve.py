"""The today context: when it syncs, what it lists and what the query answers.

All scenarios run a real `ark serve`; the tasks plugin writes its own `context.md` inside
its data directory and every observation comes through MCP/HTTP, plain git and the file
itself. Due times are built relative to the injected virtual clock (`start_serve(clock=...)`,
the production `Scheduler(clock=..., sleep=...)` seam): the serving clock stands still until
the scenario advances it, so scan boundaries are staged deterministically instead of waited
out in real minutes.
"""

import json
import time
from datetime import datetime, timedelta, timezone

import httpx
from test_confirmation import CORE_TOML, ENV, tool_call
from test_operation_isolation_serve import mcp, turn
from test_tasks_create_serve import commits, touched_files
from virtual_clock import VirtualClock, settle

ECHO_BACKEND = '''async def setup(ctx):
    await ctx.context("第二插件发布的上下文正文，用来验证注入顺序与截断。" * 20)
'''


def day_zone(now_utc):
    """A fixed offset with at least two hours of local day left, so a due time late tonight
    is comfortably after `now` on the same local date, whatever the wall clock says."""
    for hours in range(12, -13, -1):
        if (now_utc + timedelta(hours=hours)).hour <= 21:
            return timezone(timedelta(hours=hours))
    raise AssertionError("no offset with two hours of day left")


def note_text(id, title, status, due_at):
    due = "null" if due_at is None else f"'{due_at}'"
    return (f"---\nid: {id}\ntitle: {title}\nstatus: {status}\n"
            f"due_at: {due}\nparent: null\n---\n{title} 的说明。\n")


def wait_for_text(server, path, wanted, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = mcp(server, "read", {"path": path})
        if not result.is_error and wanted in result.content[0].text:
            return result.content[0].text
        time.sleep(0.05)
    raise AssertionError(f"{wanted!r} never appeared in {path}")


def read_context(server):
    result = mcp(server, "read", {"path": "Ark 工作区/tasks/context.md"})
    assert not result.is_error, result.content
    return result.content[0].text


def wait_for_commits(server, baseline, timeout=60):
    """A scan writes the file and commits its snapshot as separate moments, so a read that
    just saw new content may precede the commit; wait until new rows appear above baseline."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = [row for row in commits(server, "plugin:tasks") if row not in baseline]
        if rows:
            return rows
        time.sleep(0.05)
    return []


def test_startup_operations_manual_edits_and_scans_keep_the_context_current(start_serve, save_manifest):
    zone = day_zone(datetime.now(timezone.utc))
    late_tonight = datetime.now(zone).replace(hour=23, minute=0, second=0, microsecond=0)
    tomorrow = late_tonight + timedelta(days=1)
    overdue_due = (datetime.now(timezone.utc) - timedelta(hours=6)).replace(microsecond=0)
    overdue_stamp = overdue_due.astimezone(zone).isoformat()
    files = {
        "Ark 工作区/tasks/overdue.md": note_text("overdue", "上周就该读完", "todo", overdue_stamp).replace(
            "parent: null\n", "parent: null\ntags: [work, 42]\n"),
        "Ark 工作区/tasks/future.md": note_text("future", "下周才开工", "todo", tomorrow.isoformat()),
        "Ark 工作区/tasks/finished.md": note_text("finished", "已完成不占位", "done", late_tonight.isoformat()),
        "Ark 工作区/tasks/plain.md": note_text("plain", "没有截止", "todo", None),
        "笔记/任务清单.md": "# 任务清单\n\n这是普通笔记，不是任务。\n",
    }
    clock = VirtualClock()
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files=files, clock=clock)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        clock.wait_for_sleepers()  # startup reminder/context work is complete; scheduler is armed
        startup = read_context(server)  # the startup sync answers before any scan boundary
        assert "## 已逾期" in startup and "上周就该读完" in startup and overdue_stamp in startup
        assert "下周才开工" not in startup and "已完成不占位" not in startup and "没有截止" not in startup
        startup_commits = commits(server, "plugin:tasks")
        # the already-overdue unfinished fixture is reminded at startup: the arming round
        # writes the channel note first and the context sync follows (rows newest first)
        assert len(startup_commits) == 2
        assert touched_files(server, startup_commits[0][0]) == ["Ark 工作区/tasks/context.md"]
        assert touched_files(server, startup_commits[1][0]) == ["Ark 工作区/tasks/notifications.md"]

        today = mcp(server, "tasks_today", {})
        assert not today.is_error
        listed = json.loads(today.content[0].text)
        assert listed == {"today": [], "overdue": [
            {"id": "overdue", "title": "上周就该读完", "status": "todo", "due_at": overdue_stamp,
             "parent": None, "start_at": None, "created_at": None, "completed_at": None, "tags": None,
             "path": "Ark 工作区/tasks/overdue.md", "body": "上周就该读完 的说明。\n"}]}
        query_commits = commits(server)
        http.get("/v1/plugins/tasks/tasks")
        mcp(server, "tasks_list_tasks", {})
        queries_wrote_nothing = commits(server) == query_commits  # queries never write
        assert queries_wrote_nothing

        created = http.post("/v1/plugins/tasks/tasks", json={
            "title": "今晚交付", "due_at": late_tonight.isoformat()}).json()
        snapshots = commits(server, "plugin:tasks")  # newest first
        assert len(snapshots) == 3  # startup context + reminder, then the create
        assert touched_files(server, snapshots[0][0]) == sorted(
            [created["path"], "Ark 工作区/tasks/context.md"])
        after_create = read_context(server)
        assert "## 今日到期" in after_create and "今晚交付" in after_create
        assert late_tonight.isoformat() in after_create and "上周就该读完" in after_create

        moved = http.patch("/v1/plugins/tasks/tasks", json={"id": created["id"], "status": "done"}).json()
        assert moved["status"] == "done"
        after_done = read_context(server)
        assert "## 今日到期" not in after_done and "今晚交付" not in after_done
        assert "## 已逾期" in after_done
        done_commits = commits(server, "plugin:tasks")
        assert touched_files(server, done_commits[0][0]) == sorted(
            [created["path"], "Ark 工作区/tasks/context.md"])

        # a handwritten file is authoritative too: the next scan boundary adopts it
        future_note = server.vault / "Ark 工作区/tasks/future.md"
        future_note.write_text(note_text("future", "下周才开工", "todo", late_tonight.isoformat()),
                               encoding="utf-8")
        hand_commits = commits(server)
        clock.advance(seconds=60)  # the next scan boundary
        context = wait_for_text(server, "Ark 工作区/tasks/context.md", "下周才开工", 90)
        assert "## 今日到期" in context
        scan_rows = wait_for_commits(server, hand_commits)  # the write and its commit are separate moments
        assert len(scan_rows) == 1
        # the adopting scan's snapshot carries its scheduler.md handled-through save too
        assert touched_files(server, scan_rows[0][0]) == [
            "Ark 工作区/tasks/context.md", "Ark 工作区/tasks/scheduler.md"]

        # an unchanged context is never written: no content change, no snapshot
        settled, settle_commits = read_context(server), commits(server)
        clock.advance(seconds=70)  # at least one scan boundary passes over an unchanged vault
        settle()  # the woken scans write nothing; give a rogue write its chance to show
        unchanged_no_snapshot = [read_context(server) == settled, commits(server) == settle_commits]
        assert unchanged_no_snapshot == [True, True]

    assert save_manifest({
        "startup_sections": sorted(section for section in ("## 今日到期", "## 已逾期") if section in startup),
        "startup_snapshot_files": [touched_files(server, row[0]) for row in startup_commits],
        "today_query": {key: [t["id"] for t in listed[key]] for key in ("today", "overdue")},
        "overdue_offset_shown": overdue_stamp in startup,
        "queries_write_nothing": queries_wrote_nothing,
        "create_snapshot_files": touched_files(server, snapshots[0][0]),
        "create_context_sections": sorted(
            section for section in ("## 今日到期", "## 已逾期") if section in after_create),
        "done_snapshot_files": touched_files(server, done_commits[0][0]),
        "manual_edit_scan_snapshot_files": touched_files(server, scan_rows[0][0]),
        "unchanged_no_snapshot": unchanged_no_snapshot,
    }) == {
        "startup_sections": ["## 已逾期"],
        "startup_snapshot_files": [["Ark 工作区/tasks/context.md"],
                                   ["Ark 工作区/tasks/notifications.md"]],
        "today_query": {"today": [], "overdue": ["overdue"]},
        "overdue_offset_shown": True,
        "queries_write_nothing": True,
        "create_snapshot_files": sorted([created["path"], "Ark 工作区/tasks/context.md"]),
        "create_context_sections": ["## 今日到期", "## 已逾期"],
        "done_snapshot_files": sorted([created["path"], "Ark 工作区/tasks/context.md"]),
        "manual_edit_scan_snapshot_files": ["Ark 工作区/tasks/context.md",
                                            "Ark 工作区/tasks/scheduler.md"],
        "unchanged_no_snapshot": [True, True],
    }


def resume(server, budget=None):
    arguments = {} if budget is None else {"budget": budget}
    result = mcp(server, "resume", arguments)
    assert not result.is_error, result.content
    return json.loads(result.content[0].text)


def context_scenario_files(zone):
    late_tonight = datetime.now(zone).replace(hour=23, minute=0, second=0, microsecond=0)
    overdue_due = (datetime.now(timezone.utc) - timedelta(hours=6)).replace(microsecond=0)
    return late_tonight, {
        "Ark 工作区/tasks/overdue.md": note_text("overdue", "上周就该读完", "todo",
                                                 overdue_due.astimezone(zone).isoformat()),
        "Ark 工作区/tasks/tonight.md": note_text("tonight", "今晚交付", "doing", late_tonight.isoformat()),
        "笔记/任务清单.md": "# 任务清单\n\n这是普通笔记，不是任务。\n",
    }


def test_resume_carries_enabled_plugin_context_within_the_leftover_budget(
    start_serve, tmp_path, monkeypatch, save_manifest
):
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    directory = home / ".ark" / "plugins" / "echo"
    directory.mkdir(parents=True)
    (directory / "backend.py").write_text(ECHO_BACKEND, encoding="utf-8")
    (directory / "ark-plugin.toml").write_text(
        'name = "echo"\nversion = "0.1.0"\nrequires_ark = "0.1"\nbackend = "backend.py:setup"\n',
        encoding="utf-8")
    zone = day_zone(datetime.now(timezone.utc))
    late_tonight, files = context_scenario_files(zone)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks", "echo"]\n', files=files)

    roomy = resume(server, budget=20000)
    assert roomy["truncated"] == []
    assert [p["name"] for p in roomy["plugins"]] == ["tasks", "echo"]  # enable order
    assert "## 今日到期" in roomy["plugins"][0]["text"] and "今晚交付" in roomy["plugins"][0]["text"]
    assert "## 已逾期" in roomy["plugins"][0]["text"] and "上周就该读完" in roomy["plugins"][0]["text"]
    assert roomy["plugins"][1]["text"].startswith("[echo]\n第二插件发布的上下文正文")

    pinch = resume(server, budget=3)  # head fits, the body is cut to its first token
    assert pinch["plugins"] == [{"name": "tasks", "text": "[tasks]\n##…"}]
    assert pinch["truncated"] == ["plugins"]

    empty = resume(server, budget=1)  # zero plugin capacity is reported, not hidden
    assert empty["plugins"] == []
    assert empty["truncated"] == ["plugins"]
    today = mcp(server, "tasks_today", {})
    full = json.loads(today.content[0].text)
    assert {key: [t["id"] for t in full[key]] for key in ("today", "overdue")} == \
        {"today": ["tonight"], "overdue": ["overdue"]}

    assert save_manifest({
        "roomy_names": [p["name"] for p in roomy["plugins"]],
        "roomy_truncated": roomy["truncated"],
        "today_shown": "今晚交付" in roomy["plugins"][0]["text"],
        "overdue_shown": "上周就该读完" in roomy["plugins"][0]["text"],
        "echo_text": roomy["plugins"][1]["text"][:12],
        "pinch": {"plugins": pinch["plugins"], "truncated": pinch["truncated"]},
        "empty": {"plugins": empty["plugins"], "truncated": empty["truncated"]},
        "full_list_via_query": {key: [t["id"] for t in full[key]] for key in ("today", "overdue")},
    }) == {
        "roomy_names": ["tasks", "echo"],
        "roomy_truncated": [],
        "today_shown": True,
        "overdue_shown": True,
        "echo_text": "[echo]\n第二插件发",
        "pinch": {"plugins": [{"name": "tasks", "text": "[tasks]\n##…"}], "truncated": ["plugins"]},
        "empty": {"plugins": [], "truncated": ["plugins"]},
        "full_list_via_query": {"today": ["tonight"], "overdue": ["overdue"]},
    }


def test_context_injection_follows_the_enabled_list_not_the_discovery_order(
    start_serve, tmp_path, monkeypatch, save_manifest
):
    """The enabled list decides the standing-layer order: an enabled home plugin listed
    before the repo plugin injects first, although discovery scans the repo plugins
    before `~/.ark/plugins`. Truncation must therefore cut later-listed plugins first."""
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    directory = home / ".ark" / "plugins" / "echo"
    directory.mkdir(parents=True)
    (directory / "backend.py").write_text(ECHO_BACKEND, encoding="utf-8")
    (directory / "ark-plugin.toml").write_text(
        'name = "echo"\nversion = "0.1.0"\nrequires_ark = "0.1"\nbackend = "backend.py:setup"\n',
        encoding="utf-8")
    zone = day_zone(datetime.now(timezone.utc))
    late_tonight, files = context_scenario_files(zone)
    server = start_serve(toml='\n[plugins]\nenabled = ["echo", "tasks"]\n', files=files)

    roomy = resume(server, budget=20000)
    assert [p["name"] for p in roomy["plugins"]] == ["echo", "tasks"]
    assert roomy["plugins"][0]["text"].startswith("[echo]")
    assert "## 已逾期" in roomy["plugins"][1]["text"]

    assert save_manifest({
        "resume_order": [p["name"] for p in roomy["plugins"]],
        "echo_first_text": roomy["plugins"][0]["text"][:12],
    }) == {
        "resume_order": ["echo", "tasks"],
        "echo_first_text": "[echo]\n第二插件发",
    }


def test_disabled_plugin_stops_injecting_and_notes_stay_searchable(
    start_serve, tmp_path, monkeypatch, save_manifest
):
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    directory = home / ".ark" / "plugins" / "echo"
    directory.mkdir(parents=True)
    (directory / "backend.py").write_text(ECHO_BACKEND, encoding="utf-8")
    (directory / "ark-plugin.toml").write_text(
        'name = "echo"\nversion = "0.1.0"\nrequires_ark = "0.1"\nbackend = "backend.py:setup"\n',
        encoding="utf-8")
    zone = day_zone(datetime.now(timezone.utc))
    late_tonight, files = context_scenario_files(zone)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks", "echo"]\n', files=files)
    before = resume(server, budget=20000)
    assert [p["name"] for p in before["plugins"]] == ["tasks", "echo"]

    config = server.vault / "ark.toml"
    config.write_text(config.read_text(encoding="utf-8").replace('["tasks", "echo"]', '["echo"]'),
                      encoding="utf-8")
    server.restart()
    after = resume(server, budget=20000)
    assert [p["name"] for p in after["plugins"]] == ["echo"]  # tasks no longer injected
    recall = mcp(server, "recall", {"query": "任务清单 普通笔记"})
    recall_text = recall.content[0].text
    assert "任务清单" in recall_text  # the note itself is still searchable

    assert save_manifest({
        "before_names": [p["name"] for p in before["plugins"]],
        "after_names": [p["name"] for p in after["plugins"]],
        "note_searchable": "任务清单" in recall_text,
        "context_file_kept": (server.vault / "Ark 工作区/tasks/context.md").is_file(),
    }) == {
        "before_names": ["tasks", "echo"],
        "after_names": ["echo"],
        "note_searchable": True,
        "context_file_kept": True,
    }


def test_agent_turn_receives_today_context_through_resume(start_serve, fake_model, save_manifest):
    zone = day_zone(datetime.now(timezone.utc))
    late_tonight, files = context_scenario_files(zone)
    fake_model.script = [tool_call("mcp__ark-core__resume"), {"content": "已读今日上下文。"}]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + '\n[plugins]\nenabled = ["tasks"]\n',
        env=ENV, files=files)
    seen = turn(server, "context-chat")
    results = [data for event, data in seen if event == "ark.tool_result"]
    resumed = json.loads(results[0]["result"])
    names = {t["function"]["name"] for t in fake_model.requests[0]["tools"]}
    assert save_manifest({
        "resume_tool_offered": "mcp__ark-core__resume" in names,
        "today_query_tool_offered": "mcp__ark-core__tasks_today" in names,
        "agent_saw_today": "## 今日到期" in results[0]["result"] and "今晚交付" in results[0]["result"],
        "agent_saw_overdue": "## 已逾期" in results[0]["result"],
        "plugins_in_resume": [p["name"] for p in resumed["plugins"]],
    }) == {
        "resume_tool_offered": True,
        "today_query_tool_offered": True,
        "agent_saw_today": True,
        "agent_saw_overdue": True,
        "plugins_in_resume": ["tasks"],
    }


def test_a_real_scan_crosses_local_midnight_on_the_production_clock_boundary(
    start_serve, save_manifest
):
    # The injected virtual clock starts just before a midnight that is hours away in wall
    # time; the scenario advances it across the boundary and the minute-level scan crosses
    # it - no fake triggers, no private calls, no real-day wait.
    now = datetime.now(timezone.utc)
    midnight = (now + timedelta(hours=6)).replace(hour=0, minute=0, second=0, microsecond=0) \
        + timedelta(days=1)
    base = midnight - timedelta(seconds=150)
    files = {
        "Ark 工作区/tasks/a-late.md": note_text(
            "a-late", "午夜前到期", "todo", (midnight - timedelta(seconds=30)).isoformat()),
        "Ark 工作区/tasks/b-morning.md": note_text(
            "b-morning", "午夜后来件", "todo", (midnight + timedelta(seconds=60)).isoformat()),
        "Ark 工作区/tasks/c-old.md": note_text(
            "c-old", "一直逾期", "todo", (midnight - timedelta(hours=2)).isoformat()),
    }
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files=files, clock=clock)

    def today_ids():
        result = mcp(server, "tasks_today", {})
        assert not result.is_error, result.content
        listed = json.loads(result.content[0].text)
        return {key: [t["id"] for t in listed[key]] for key in ("today", "overdue")}

    before = today_ids()  # the injected clock reads 23:57:30Z: a-late is due today, b is not
    assert before == {"today": ["a-late"], "overdue": ["c-old"]}
    context = read_context(server)
    assert "午夜前到期" in context and "午夜后来件" not in context

    clock.advance(seconds=220)  # past midnight and past b-morning's due: the scan flips both
    deadline = time.time() + 90
    crossed = None
    while time.time() < deadline:
        crossed = today_ids()
        # past midnight a-late has flipped to overdue and b-morning - due one minute after
        # midnight, already passed - lists as overdue too; nothing is due later today
        if crossed == {"today": [], "overdue": ["c-old", "a-late", "b-morning"]}:
            break
        time.sleep(0.5)
    assert crossed == {"today": [], "overdue": ["c-old", "a-late", "b-morning"]}, crossed

    crossed_context = wait_for_text(server, "Ark 工作区/tasks/context.md", "午夜后来件", 90)
    assert "## 今日到期" not in crossed_context and "## 已逾期" in crossed_context
    assert "午夜前到期" in crossed_context and "一直逾期" in crossed_context

    assert save_manifest({
        "before_midnight": before,
        "before_midnight_context": ["午夜前到期" in context, "午夜后来件" not in context],
        "after_midnight": crossed,
        "context_follows_the_scan": ["午夜后来件" in crossed_context,
                                     "午夜前到期" in crossed_context,
                                     "## 今日到期" not in crossed_context],
    }) == {
        "before_midnight": {"today": ["a-late"], "overdue": ["c-old"]},
        "before_midnight_context": [True, True],
        "after_midnight": {"today": [], "overdue": ["c-old", "a-late", "b-morning"]},
        "context_follows_the_scan": [True, True, True],
    }
