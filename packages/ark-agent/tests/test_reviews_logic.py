"""The weekly/monthly review aggregation of the tasks plugin, as pure logic.

A review run covers the period that has just fully ended: the ISO week (Monday first)
one week back from the run's clock moment, or the previous calendar month. Every
completion is bucketed by the calendar date its own `completed_at` offset gives it - the
same principle the today lists apply to due times. These supplement the real-service
scenarios in `test_reviews_serve.py`.
"""

import importlib.util
from datetime import date, datetime, timezone
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "tasks_backend", Path(__file__).resolve().parents[3] / "plugins" / "tasks" / "backend.py")
backend = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backend)

NOW = datetime(2026, 11, 30, 0, 5, tzinfo=timezone.utc)  # Monday, just past the weekly fire


def task(id, status, due_at=None, completed_at=None, title=None):
    return {"id": id, "title": title or f"任务 {id}", "status": status, "due_at": due_at,
            "completed_at": completed_at, "parent": None,
            "path": f"Ark 工作区/tasks/{id}.md", "body": ""}


def test_weekly_frame_is_the_iso_week_that_just_ended():
    frame = backend.review_frame(NOW, "weekly")
    assert frame["label"] == "2026-W48"
    assert frame["start"] == date(2026, 11, 23) and frame["end"] == date(2026, 11, 29)

    # late on Sunday the previous week is the one that has fully ended
    sunday = datetime(2026, 11, 29, 23, 0, tzinfo=timezone.utc)
    frame = backend.review_frame(sunday, "weekly")
    assert frame["label"] == "2026-W47"
    assert frame["start"] == date(2026, 11, 16) and frame["end"] == date(2026, 11, 22)

    # minutes before the boundary fire, the week that ended yesterday is already the one
    # a catch-up run would name - so the imminent fire deduplicates against it
    frame = backend.review_frame(datetime(2026, 11, 30, 0, 1, tzinfo=timezone.utc), "weekly")
    assert frame["label"] == "2026-W48"


def test_monthly_frame_is_the_month_that_just_ended_and_labels_zero_pad():
    frame = backend.review_frame(datetime(2026, 12, 1, 0, 7, tzinfo=timezone.utc), "monthly")
    assert frame["label"] == "2026-11"
    assert frame["start"] == date(2026, 11, 1) and frame["end"] == date(2026, 11, 30)

    # mid-month and across the year edge
    assert backend.review_frame(datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc), "monthly")["label"] == "2026-11"
    frame = backend.review_frame(datetime(2027, 1, 1, 0, 7, tzinfo=timezone.utc), "monthly")
    assert frame["label"] == "2026-12" and frame["end"] == date(2026, 12, 31)

    # single-digit months and weeks carry the leading zero in the file stem
    assert backend.review_frame(datetime(2026, 3, 15, tzinfo=timezone.utc), "monthly")["label"] == "2026-02"
    assert backend.review_frame(datetime(2026, 2, 9, tzinfo=timezone.utc), "weekly")["label"] == "2026-W06"


def test_completions_bucket_by_their_own_offset_date():
    records = [
        task("week-one", "done", completed_at="2026-11-25T18:00:00+08:00"),
        # UTC instant is Monday Nov 30 03:00Z, but the stamp's own -05:00 date is
        # Sunday Nov 29: it belongs to the ended week, not the new one
        task("carry-in", "done", completed_at="2026-11-29T22:00:00-05:00"),
        # UTC instant is Sunday Nov 29 11:00Z, but the stamp's own +14:00 date is
        # Monday Nov 30: it belongs to the new week, not the ended one
        task("carry-out", "done", completed_at="2026-11-30T01:00:00+14:00"),
        task("earlier", "done", completed_at="2026-11-10T09:00:00+08:00"),
        task("nostamp", "done"),
        task("next-week", "done", completed_at="2026-12-02T10:00:00+08:00"),
    ]
    lists = backend.review_lists(records, NOW, backend.review_frame(NOW, "weekly"))
    assert [t["id"] for t in lists["completed"]] == ["week-one", "carry-in"]
    assert all(t["id"] not in {"carry-out", "earlier", "nostamp", "next-week"}
               for group in lists.values() for t in group)


def test_overdue_and_pending_split_exactly_like_the_today_lists():
    records = [
        task("late-one", "todo", due_at="2026-11-20T18:00:00+08:00"),
        task("earlier-today", "todo", due_at="2026-11-30T08:00:00+08:00"),  # Nov 30 00:00Z, before NOW
        task("future-one", "doing", due_at="2026-12-15T09:00:00+08:00"),
        task("nodue-one", "todo"),
        task("week-one", "done", completed_at="2026-11-25T18:00:00+08:00"),
    ]
    lists = backend.review_lists(records, NOW, backend.review_frame(NOW, "weekly"))
    assert [t["id"] for t in lists["overdue"]] == ["late-one", "earlier-today"]
    assert [t["id"] for t in lists["pending"]] == ["future-one", "nodue-one"]
    # overdue tasks never repeat in the pending list; done tasks appear in neither
    assert "late-one" not in [t["id"] for t in lists["pending"]]


def test_lists_sort_deterministically_across_offsets():
    records = [
        # equal completion instants fall back to the stable ID
        task("bbb", "done", completed_at="2026-11-25T09:00:00+08:00"),   # 01:00Z
        task("aaa", "done", completed_at="2026-11-25T01:00:00+00:00"),   # 01:00Z
        task("ccc", "done", completed_at="2026-11-24T20:00:00-05:00"),   # also 01:00Z
        task("late-bbb", "todo", due_at="2026-11-20T09:00:00+08:00"),    # 01:00Z
        task("late-aaa", "todo", due_at="2026-11-20T01:00:00+00:00"),    # 01:00Z
    ]
    lists = backend.review_lists(records, NOW, backend.review_frame(NOW, "weekly"))
    assert [t["id"] for t in lists["completed"]] == ["aaa", "bbb", "ccc"]
    assert [t["id"] for t in lists["overdue"]] == ["late-aaa", "late-bbb"]


def test_rendering_pins_the_format_and_is_deterministic():
    records = [
        task("week-one", "done", "2026-12-15T09:00:00+08:00", "2026-11-25T18:00:00+08:00", title="周内交付"),
        task("carry-in", "done", None, "2026-11-29T22:00:00-05:00", title="偏移归入"),
        task("late-one", "todo", "2026-11-20T18:00:00+08:00", title="早已逾期"),
        task("doing-one", "doing", "2026-12-15T09:00:00+08:00", title="进行中事项"),
        task("nodue-one", "todo", None, title="无截止事项"),
    ]
    frame = backend.review_frame(NOW, "weekly")
    rendered = backend.render_review(frame, backend.review_lists(records, NOW, frame))
    assert rendered == (
        "# 2026-W48 任务周报\n"
        "\n"
        "覆盖 2026-11-23 至 2026-11-29。\n"
        "\n"
        "本周期完成 2 · 当前逾期 1 · 当前未完成 3\n"
        "\n"
        "## 本周期完成\n"
        "\n"
        "- [[week-one|周内交付]]（完成于 2026-11-25）\n"
        "- [[carry-in|偏移归入]]（完成于 2026-11-29）\n"
        "\n"
        "## 当前逾期\n"
        "\n"
        "- [[late-one|早已逾期]]（截止 2026-11-20T18:00:00+08:00）\n"
        "\n"
        "## 待办与进行中\n"
        "\n"
        "- [doing] [[doing-one|进行中事项]]（截止 2026-12-15T09:00:00+08:00）\n"
        "- [todo] [[nodue-one|无截止事项]]\n"
        "\n"
        "## 口径\n"
        "\n"
        "- 完成时间取任务笔记的 `completed_at`（插件在任务经 API 置为 done 时写入），"
        "按该时刻自身 UTC 偏移换算的日历日归入周期。\n"
        "- 手工完成的任务文件若缺失 `completed_at`，不在完成清单中。\n"
        "- 「当前逾期」与「待办与进行中」互斥：逾期任务只列在逾期一节。"
    )
    assert rendered == backend.render_review(frame, backend.review_lists(records, NOW, frame))


def test_rendering_answers_empty_sections_and_the_monthly_title():
    moment = datetime(2026, 12, 1, 0, 7, tzinfo=timezone.utc)
    frame = backend.review_frame(moment, "monthly")
    rendered = backend.render_review(frame, backend.review_lists([], moment, frame))
    assert rendered.startswith("# 2026-11 任务月报\n")
    assert rendered.count("（无）") == 3  # every section says so, the stats line still renders
    assert "本周期完成 0 · 当前逾期 0 · 当前未完成 0" in rendered
    assert rendered == backend.render_review(frame, backend.review_lists([], NOW, frame))


def test_yearly_frame_is_the_whole_current_year_and_unknown_kinds_are_refused():
    import pytest
    frame = backend.review_frame(NOW, "yearly")
    assert frame["label"] == "2026"
    assert frame["start"] == date(2026, 1, 1) and frame["end"] == date(2026, 12, 31)
    assert backend.review_frame(datetime(2027, 3, 8, tzinfo=timezone.utc), "yearly")["label"] == "2027"
    with pytest.raises(ValueError):
        backend.review_frame(NOW, "daily")  # there is no daily report to frame


def test_rendering_titles_the_yearly_report_deterministically():
    frame = backend.review_frame(NOW, "yearly")
    rendered = backend.render_review(frame, backend.review_lists([], NOW, frame))
    assert rendered.startswith("# 2026 任务年报\n")
    assert "覆盖 2026-01-01 至 2026-12-31。" in rendered
    assert rendered.count("（无）") == 3
    assert rendered == backend.render_review(frame, backend.review_lists([], NOW, frame))


# ------------------------------------------- 生成记录的回顾筛选（票 oi-02） --


def tagged(id, status, tags=None, due_at=None, completed_at=None, title=None, body=""):
    record = task(id, status, due_at=due_at, completed_at=completed_at, title=title)
    record["tags"] = tags
    record["body"] = body
    return record


def test_filter_records_without_arguments_passes_everything_through():
    records = [tagged("a", "done", ["工作"]), tagged("b", "todo", None)]
    assert backend.filter_records(records, None, None) == records
    assert backend.filter_records(records, [], None) == records  # empty list = no constraint
    assert backend.filter_records(records, None, "") == records  # empty query = no constraint


def test_filter_records_tags_require_every_requested_tag():
    records = [
        tagged("work-report", "done", ["工作", "报告"]),
        tagged("work-only", "done", ["工作"]),
        tagged("life", "done", ["生活"]),
        tagged("untagged", "done", None),
    ]
    assert [r["id"] for r in backend.filter_records(records, ["工作"], None)] == ["work-report", "work-only"]
    # several tags: AND semantics - the record must carry all of them
    assert [r["id"] for r in backend.filter_records(records, ["工作", "报告"], None)] == ["work-report"]
    assert backend.filter_records(records, ["不存在的"], None) == []


def test_filter_records_query_matches_title_and_body_case_insensitively():
    records = [
        tagged("title-hit", "done", None, title="Reply to Reviewers"),
        tagged("body-hit", "done", None, title="无关标题", body="Read PAPER notes."),
        tagged("miss", "done", None, title="周末采购", body="买菜清单。"),
    ]
    assert [r["id"] for r in backend.filter_records(records, None, "review")] == ["title-hit"]
    assert [r["id"] for r in backend.filter_records(records, None, "PAPER")] == ["body-hit"]
    assert [r["id"] for r in backend.filter_records(records, None, "采购")] == ["miss"]
    # tag and query combine (both must hold)
    records = [
        tagged("both", "done", ["工作"], title="Review the drafts"),
        tagged("tag-only", "done", ["工作"], title="无关键词"),
        tagged("query-only", "done", ["生活"], title="Review again"),
    ]
    assert [r["id"] for r in backend.filter_records(records, ["工作"], "review")] == ["both"]


def test_filter_records_refuses_invalid_types_without_guessing():
    import pytest
    with pytest.raises(ValueError):
        backend.filter_records([], "工作", None)  # tags must be a list
    with pytest.raises(ValueError):
        backend.filter_records([], [7], None)  # tag elements must be strings
    with pytest.raises(ValueError):
        backend.filter_records([], [""], None)  # blank tags are refused, not skipped
    with pytest.raises(ValueError):
        backend.filter_records([], None, 7)  # query must be a string or null


def test_review_scope_names_the_active_filter_for_the_calibre_note():
    assert backend.review_scope(None, None) is None
    assert backend.review_scope([], "  ") is None  # blank query states nothing
    assert backend.review_scope(["工作"], None) == "须带有标签 工作"
    assert backend.review_scope(["工作", "报告"], None) == "须带有标签 工作+报告"
    assert backend.review_scope(None, "paper") == "标题或描述含关键词 “paper”"
    assert backend.review_scope(["工作"], "paper") == "须带有标签 工作；标题或描述含关键词 “paper”"


def test_rendering_states_the_filter_scope_inside_the_calibre_section():
    records = [tagged("week-one", "done", ["工作"], completed_at="2026-11-25T18:00:00+08:00")]
    frame = backend.review_frame(NOW, "weekly")
    unfiltered = backend.render_review(frame, backend.review_lists(records, NOW, frame))
    assert "回顾筛选" not in unfiltered  # no parameters: the calibre section is untouched

    scoped = backend.render_review(frame, backend.review_lists(records, NOW, frame),
                                   scope="须带有标签 工作")
    assert scoped.startswith(unfiltered.split("## 口径")[0])  # stats and sections identical
    assert "- 本篇聚合遵循回顾筛选：须带有标签 工作。" in scoped
