"""The confirmation card's sentence: what a call will do, in the user's terms."""

from __future__ import annotations

from ark_core.describe import describe_action


def test_a_write_names_the_note_and_that_it_may_overwrite():
    text = describe_action("write", {"path": "笔记/三体.md", "content": "很长很长"})
    assert "笔记/三体.md" in text
    assert "覆盖" in text


def test_a_patch_says_it_changes_the_body():
    assert describe_action("patch", {"path": "笔记/三体.md", "find": "a"}) == "会修改 笔记/三体.md 的正文"


def test_set_props_lists_the_frontmatter_keys_it_touches():
    text = describe_action("set_props", {"path": "笔记/三体.md", "props": {"tags": ["科幻"], "aliases": []}})
    assert text == "会改 笔记/三体.md 的 frontmatter：tags, aliases"


def test_set_props_without_extra_keys_stays_short():
    assert describe_action("set_props", {"path": "a.md"}) == "会改 a.md 的 frontmatter"


def test_a_move_names_both_ends():
    assert describe_action("move", {"from": "收件箱.md", "to": "笔记/x.md"}) == "会把 收件箱.md 移到 笔记/x.md"


def test_undo_shows_the_short_commit():
    assert describe_action("undo", {"commit": "3c9f1a2b7d"}) == "会撤销快照 3c9f1a2"


def test_undo_without_a_commit_says_the_latest():
    assert describe_action("undo", {}) == "会撤销最近的快照"


def test_remember_shows_what_would_be_remembered():
    text = describe_action("remember", {"text": "用户偏好中文"})
    assert text == "会记下一条记忆：用户偏好中文"


def test_a_memory_edit_names_the_entry():
    assert describe_action("edit", {"id": "m-20261116-a1b2"}) == "会改记忆条目 m-20261116-a1b2"


def test_an_external_tool_says_it_is_not_on_the_trusted_list():
    text = describe_action("mcp__demo__append_record", {"text": "x"})
    assert text == "会调用外部工具 demo/append_record（不在免确认名单）"


def test_an_ark_core_tool_is_described_by_its_own_name():
    assert describe_action("mcp__ark-core__read", {"path": "a.md"}) == "会读取 a.md"


def test_an_unknown_tool_falls_back_to_its_name():
    assert describe_action("something_new", {}) == "会调用 something_new"


def test_a_very_long_value_is_shortened():
    text = describe_action("remember", {"text": "x" * 200})
    assert len(text) < 90
    assert text.endswith("…")
