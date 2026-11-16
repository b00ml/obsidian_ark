"""The session files: what a conversation holds, and what it refuses to hold."""

import json
from pathlib import Path

from ark_core import session_store


def _turn(user: str, assistant: str = "", *, at: str = "2026-11-16T10:00:00+08:00", **extra) -> dict:
    return {"at": at, "user": user, "assistant": assistant, **extra}


def test_a_turn_is_written_and_read_back(tmp_path: Path) -> None:
    session_store.append_turn(tmp_path, "s1", _turn("帮我整理收件箱", "整理好了"))

    record = session_store.load(tmp_path, "s1")
    assert record is not None
    assert record["session_id"] == "s1"
    assert len(record["turns"]) == 1
    assert record["turns"][0]["assistant"] == "整理好了"
    assert session_store.record_path(tmp_path, "s1") == tmp_path / ".ark" / "sessions" / "s1.json"


def test_a_missing_session_is_none_not_an_error(tmp_path: Path) -> None:
    assert session_store.load(tmp_path, "nope") is None


def test_an_unreadable_file_is_skipped_by_the_list(tmp_path: Path) -> None:
    session_store.append_turn(tmp_path, "good", _turn("第一句"))
    (session_store.session_root(tmp_path) / "broken.json").write_text("{not json", encoding="utf-8")

    rows = session_store.list_sessions(tmp_path)
    assert [row["session_id"] for row in rows] == ["good"]


def test_the_title_is_the_first_thing_the_user_said(tmp_path: Path) -> None:
    session_store.append_turn(tmp_path, "s1", _turn("  帮我把  收件箱 整理一下  "))
    record = session_store.load(tmp_path, "s1")
    assert record is not None
    assert record["title"] == "帮我把 收件箱 整理一下"
    assert record["title_source"] == "auto"


def test_a_long_first_message_is_shortened(tmp_path: Path) -> None:
    long_text = "这是一段很长的开场白" * 6
    record = session_store.append_turn(tmp_path, "s1", _turn(long_text))
    assert len(record["title"]) == session_store.TITLE_CHARS + 1
    assert record["title"].endswith("…")


def test_no_user_text_leaves_the_title_empty_instead_of_a_timestamp(tmp_path: Path) -> None:
    record = session_store.append_turn(tmp_path, "s1", _turn(""))
    assert record["title"] == ""
    assert record["title_source"] == "auto"

    # The next turn that says something names it; the empty one never becomes a date.
    record = session_store.append_turn(tmp_path, "s1", _turn("第二个问题"))
    assert record["title"] == "第二个问题"


def test_a_title_the_user_chose_survives_later_turns(tmp_path: Path) -> None:
    session_store.append_turn(tmp_path, "s1", _turn("第一句话"))
    session_store.rename(tmp_path, "s1", "  我的对话  ")
    record = session_store.append_turn(tmp_path, "s1", _turn("第二句话"))

    assert record["title"] == "我的对话"
    assert record["title_source"] == "user"


def test_renaming_a_missing_session_returns_none(tmp_path: Path) -> None:
    assert session_store.rename(tmp_path, "nope", "标题") is None


def test_totals_add_up_per_turn(tmp_path: Path) -> None:
    session_store.append_turn(tmp_path, "s1", _turn("一", usage={"input": 100, "output": 20}))
    record = session_store.append_turn(tmp_path, "s1", _turn("二", usage={"input": 50, "output": 5}))

    assert record["totals"] == {"turns": 2, "input": 150, "output": 25}
    assert session_store.summary_row(record)["tokens"] == 175


def test_the_list_is_newest_first_and_takes_a_limit(tmp_path: Path) -> None:
    session_store.append_turn(tmp_path, "old", _turn("旧", at="2026-11-01T09:00:00+08:00"))
    session_store.append_turn(tmp_path, "new", _turn("新", at="2026-11-16T09:00:00+08:00"))

    assert [row["session_id"] for row in session_store.list_sessions(tmp_path)] == ["new", "old"]
    assert [row["session_id"] for row in session_store.list_sessions(tmp_path, limit=1)] == ["new"]


def test_delete_reports_whether_it_removed_anything(tmp_path: Path) -> None:
    session_store.append_turn(tmp_path, "s1", _turn("一"))
    assert session_store.delete(tmp_path, "s1") is True
    assert session_store.load(tmp_path, "s1") is None
    assert session_store.delete(tmp_path, "s1") is False


def test_prune_keeps_the_newest(tmp_path: Path) -> None:
    import os
    import time

    for index in range(4):
        session_store.append_turn(tmp_path, f"s{index}", _turn(f"第 {index} 句"))
        path = session_store.record_path(tmp_path, f"s{index}")
        # Written in a loop, the four files can land on the same mtime; stagger them explicitly.
        stamp = time.time() - (10 - index)
        os.utime(path, (stamp, stamp))

    removed = session_store.prune(tmp_path, keep=1)
    assert removed == 3
    remaining = session_store.list_sessions(tmp_path)
    assert [row["session_id"] for row in remaining] == ["s3"]


def test_flatten_replays_only_the_two_speakers(tmp_path: Path) -> None:
    session_store.append_turn(
        tmp_path,
        "s1",
        _turn("问题一", "回答一", tools=[{"tool": "search", "ok": True}]),
    )
    record = session_store.append_turn(tmp_path, "s1", _turn("问题二", "回答二"))

    assert session_store.flatten(record) == [
        {"role": "user", "content": "问题一"},
        {"role": "assistant", "content": "回答一"},
        {"role": "user", "content": "问题二"},
        {"role": "assistant", "content": "回答二"},
    ]


def test_a_turn_without_an_answer_still_replays_its_question(tmp_path: Path) -> None:
    record = session_store.append_turn(tmp_path, "s1", _turn("只问了没答", error="model error"))
    assert session_store.flatten(record) == [{"role": "user", "content": "只问了没答"}]


def test_the_file_is_utf8_and_pretty(tmp_path: Path) -> None:
    session_store.append_turn(tmp_path, "s1", _turn("中文"))
    raw = session_store.record_path(tmp_path, "s1").read_text(encoding="utf-8")

    assert "中文" in raw  # not \u escaped
    assert json.loads(raw)["turns"][0]["user"] == "中文"
    assert "\n  " in raw
