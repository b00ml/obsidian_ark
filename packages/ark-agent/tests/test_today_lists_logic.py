"""The today/overdue split of the tasks plugin, as pure logic.

"Today" is the date each task's own UTC offset gives its due time; the same offset defines
"now" for that comparison. Overdue is the absolute comparison against the scanning clock.
These supplement the real-service scenarios in `test_today_context_serve.py`.
"""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "tasks_backend", Path(__file__).resolve().parents[3] / "plugins" / "tasks" / "backend.py")
backend = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backend)

NOW = datetime(2026, 11, 17, 14, 30, tzinfo=timezone.utc)  # 22:30 in +08:00


def task(id, status, due_at, title=None):
    return {"id": id, "title": title or f"任务 {id}", "status": status,
            "due_at": due_at, "parent": None, "path": f"Ark 工作区/tasks/{id}.md", "body": ""}


def test_done_and_undated_tasks_never_enter_the_lists():
    records = [
        task("a-done", "done", "2026-11-17T23:00:00+08:00"),
        task("b-nodue", "todo", None),
        task("c-doing", "doing", "2026-11-17T23:00:00+08:00"),
    ]
    lists = backend.today_lists(records, NOW)
    assert [t["id"] for t in lists["today"]] == ["c-doing"]
    assert lists["overdue"] == []


def test_overdue_is_the_absolute_comparison_including_earlier_today():
    records = [
        task("yesterday", "todo", "2026-11-16T09:00:00+08:00"),
        task("earlier-today", "todo", "2026-11-17T08:00:00+08:00"),  # 00:00Z, well before NOW
    ]
    assert [t["id"] for t in backend.today_lists(records, NOW)["overdue"]] == \
        ["yesterday", "earlier-today"]


def test_today_is_the_date_in_each_tasks_own_offset():
    records = [task("late-tonight", "todo", "2026-11-17T23:30:00+08:00")]  # 15:30Z
    assert [t["id"] for t in backend.today_lists(records, NOW)["today"]] == ["late-tonight"]

    # the same task one local minute past midnight is overdue, not today
    after_midnight = datetime(2026, 11, 17, 16, 0, tzinfo=timezone.utc)  # 00:00 +08:00 next day
    assert [t["id"] for t in backend.today_lists(records, after_midnight)["overdue"]] == ["late-tonight"]

    # tomorrow, in any offset, is neither today nor overdue
    records.append(task("tomorrow", "todo", "2026-11-18T00:30:00+08:00"))
    assert backend.today_lists(records, NOW) == {
        "today": backend.today_lists([records[0]], NOW)["today"], "overdue": []}


def test_the_due_moment_itself_is_today_and_one_instant_later_is_overdue():
    due = datetime(2026, 11, 17, 23, 0, tzinfo=timezone(+timedelta(hours=8)))
    records = [task("edge", "todo", due.isoformat())]
    assert [t["id"] for t in backend.today_lists(records, due)["today"]] == ["edge"]
    assert [t["id"] for t in backend.today_lists(records, due + timedelta(microseconds=1))["overdue"]] == ["edge"]


def test_lists_sort_by_absolute_due_time_then_stable_id_across_offsets():
    records = [
        task("bbb-late", "todo", "2026-11-17T09:00:00+08:00"),    # 01:00Z
        task("aaa-early", "todo", "2026-11-17T01:00:00+00:00"),   # 01:00Z, same absolute moment
        task("mmm-sooner", "todo", "2026-11-16T20:00:00-05:00"),  # also 01:00Z
    ]
    # absolute order decides; equal moments fall back to the stable ID
    assert [t["id"] for t in backend.today_lists(records, NOW)["overdue"]] == \
        ["aaa-early", "bbb-late", "mmm-sooner"]


def test_rendering_shows_offsets_status_and_id_and_is_deterministic():
    records = [
        task("today-one", "doing", "2026-11-17T23:30:00+08:00", title="今晚交付"),
        task("old-one", "todo", "2026-11-10T09:00:00+05:00", title="上周遗留"),
    ]
    rendered = backend.render_today(backend.today_lists(records, NOW))
    assert rendered == (
        "## 今日到期\n"
        "- [doing] 今晚交付（id: today-one，截止 2026-11-17T23:30:00+08:00）\n"
        "## 已逾期\n"
        "- [todo] 上周遗留（id: old-one，截止 2026-11-10T09:00:00+05:00）"
    )
    assert rendered == backend.render_today(backend.today_lists(records, NOW))


def test_rendering_omits_empty_sections_and_answers_without_tasks():
    assert backend.render_today(backend.today_lists([], NOW)) == "今日无到期或逾期的任务。"
    only_overdue = backend.render_today(backend.today_lists(
        [task("old", "todo", "2026-11-01T00:00:00+00:00")], NOW))
    assert only_overdue.startswith("## 已逾期\n") and "今日到期" not in only_overdue
