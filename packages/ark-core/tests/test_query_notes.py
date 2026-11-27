"""`query_notes`, observed through the tool result and the vault files.

`notes_meta` is derived from the Markdown, so every assertion here starts from a vault file
and reads back what the tool says about it. Nothing imports ark_core internals.
"""

import hashlib
import subprocess


def rows(server, **arguments) -> list[dict]:
    """Call `query_notes` and return its records; fails the test if the tool errored."""
    result = server.call("query_notes", **arguments)
    assert not result.is_error, result.content
    return result.structured_content["result"]


def add_notes(vault, notes: dict[str, str]) -> None:
    """Write notes into the vault and commit them, so the tree stays clean for other checks."""
    for rel, text in notes.items():
        path = vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    for args in (["add", "--", *notes], ["commit", "-q", "-m", "add query notes"]):
        subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
            cwd=vault,
            check=True,
            capture_output=True,
        )


def by_path(server, **arguments) -> dict[str, dict]:
    return {row["path"]: row for row in rows(server, **arguments)}


def test_query_notes_lists_every_note_with_its_folder_and_title(ark_server):
    found = by_path(ark_server)

    assert set(found) == {"笔记/方舟计划.md", "笔记/读书/三体.md", "收件箱.md", "raw/原文.md"}
    assert found["笔记/读书/三体.md"]["folder"] == "笔记/读书"
    assert found["收件箱.md"]["folder"] == ""
    assert found["笔记/读书/三体.md"]["title"] == "三体"
    assert found["收件箱.md"]["title"] == "收件箱"


def test_query_notes_reports_each_notes_content_hash_of_the_file_bytes(ark_server):
    """The hash is the note's identity: the same raw bytes the write tools book against."""
    found = by_path(ark_server)

    for path, row in found.items():
        assert row["content_hash"] == hashlib.sha256((ark_server.vault / path).read_bytes()).hexdigest()


def test_query_notes_reports_summary_status_and_order_from_the_frontmatter(ark_server):
    add_notes(
        ark_server.vault,
        {
            "笔记/综述.md": (
                "---\n"
                "summary: 一段话的摘要。\n"
                "status: Draft\n"
                "order_pos: 2.5\n"
                "---\n"
                "# 综述\n\n正文。\n"
            ),
            "笔记/无属性.md": "# 无属性\n\n正文。\n",
        },
    )

    found = by_path(ark_server)

    assert found["笔记/综述.md"]["summary"] == "一段话的摘要。"
    assert found["笔记/综述.md"]["status"] == "draft"  # normalized to lowercase
    assert found["笔记/综述.md"]["order_pos"] == 2.5
    assert found["笔记/无属性.md"]["summary"] == ""
    assert found["笔记/无属性.md"]["status"] == ""
    assert found["笔记/无属性.md"]["order_pos"] is None


def test_query_notes_folder_selects_a_directory_and_everything_under_it(ark_server):
    vault = ark_server.vault
    (vault / "笔记/读书二").mkdir()
    (vault / "笔记/读书二/三体二.md").write_text("# 三体二\n\n续集。\n", encoding="utf-8")

    def paths(**arguments) -> list[str]:
        return sorted(row["path"] for row in rows(ark_server, **arguments))

    assert paths(folder="笔记") == [
        "笔记/方舟计划.md", "笔记/读书/三体.md", "笔记/读书二/三体二.md",
    ]
    # A sibling that merely starts with the same characters is a different directory.
    assert paths(folder="笔记/读书") == ["笔记/读书/三体.md"]
    assert paths(folder="笔记/读书/") == ["笔记/读书/三体.md"]


def test_query_notes_refuses_a_folder_outside_the_vault_or_inside_ark(ark_server):
    for folder in ("../外面", "ark", ".ark", ".env", str(ark_server.vault / "笔记")):
        assert ark_server.call("query_notes", folder=folder).is_error, folder


def test_query_notes_tags_all_requires_every_tag_and_tags_any_requires_one(ark_server):
    add_notes(
        ark_server.vault,
        {
            "笔记/两者.md": "---\ntags: [读书, 科幻]\n---\n# 两者\n\n正文。\n",
            "笔记/只有读书.md": "---\ntags: [读书]\n---\n# 只有读书\n\n正文。\n",
            "笔记/行内.md": "# 行内\n\n正文 #科幻/经典\n",
        },
    )

    def paths(**arguments) -> list[str]:
        return sorted(row["path"] for row in rows(ark_server, **arguments))

    assert paths(tags_all=["读书"]) == ["笔记/两者.md", "笔记/只有读书.md"]
    assert paths(tags_all=["读书", "科幻"]) == ["笔记/两者.md"]
    assert paths(tags_any=["科幻", "科幻/经典"]) == ["笔记/两者.md", "笔记/行内.md"]
    # Case and a leading `#` are the note-author's spelling, not a different tag.
    assert paths(tags_all=["#读书"]) == ["笔记/两者.md", "笔记/只有读书.md"]
    assert paths(tags_all=["不存在"]) == []
    assert paths(tags_all=[], tags_any=[]) == sorted(paths())


def test_query_notes_combines_a_folder_with_a_tag(ark_server):
    add_notes(
        ark_server.vault,
        {
            "笔记/甲.md": "---\ntags: [科幻]\n---\n# 甲\n",
            "别处/乙.md": "---\ntags: [科幻]\n---\n# 乙\n",
        },
    )

    found = rows(ark_server, folder="笔记", tags_all=["科幻"])

    assert [row["path"] for row in found] == ["笔记/甲.md"]


def test_query_notes_where_props_matches_scalars_and_list_membership(ark_server):
    add_notes(
        ark_server.vault,
        {
            "笔记/甲.md": "---\ntype: Note\n评分: 5\n---\n# 甲\n",
            "笔记/乙.md": "---\ntype: note\n评分: 3\ntopics: [环境, 设计]\n---\n# 乙\n",
            "笔记/丙.md": "---\ntype: 日志\n---\n# 丙\n",
        },
    )

    def paths(**arguments) -> set[str]:
        return {row["path"] for row in rows(ark_server, **arguments)}

    # A string property compares case-insensitively.
    assert paths(where_props={"type": "note"}) == {"笔记/甲.md", "笔记/乙.md"}
    # A number compares by value, not by its text form.
    assert paths(where_props={"评分": 5}) == {"笔记/甲.md"}
    # A list property matches when it contains the value.
    assert paths(where_props={"topics": "设计"}) == {"笔记/乙.md"}
    # Every given property must match.
    assert paths(where_props={"type": "note", "评分": 3}) == {"笔记/乙.md"}
    assert paths(where_props={"type": "不存在"}) == set()
    # An absent property matches nothing, and asks for nothing when the map is empty.
    assert paths(where_props={"没有这个键": "x"}) == set()
    assert paths(where_props={}) == paths()


def test_query_notes_status_selects_the_normalized_property(ark_server):
    add_notes(
        ark_server.vault,
        {
            "笔记/草稿.md": "---\nstatus: Draft\n---\n# 草稿\n",
            "笔记/定稿.md": "---\nstatus: published\n---\n# 定稿\n",
            "笔记/未标.md": "# 未标\n",
        },
    )

    def paths(**arguments) -> set[str]:
        return {row["path"] for row in rows(ark_server, **arguments)}

    assert paths(status="draft") == {"笔记/草稿.md"}  # matched case-insensitively
    assert paths(status="PUBLISHED") == {"笔记/定稿.md"}
    assert paths(status="不存在") == set()


def test_query_notes_orphan_finds_notes_with_no_links_either_way(ark_server):
    """A note's degrees count its resolved outlinks and its backlinks; an island has neither."""
    add_notes(
        ark_server.vault,
        {
            "链接/枢纽.md": "# 枢纽\n\n见 [[孤岛目标]]。\n",
            "链接/孤岛目标.md": "# 孤岛目标\n\n只有入链。\n",
            "链接/孤岛.md": "# 孤岛\n\n谁也不指向我。\n",
        },
    )

    found = {row["path"]: (row["out_degree"], row["in_degree"]) for row in rows(ark_server)}

    assert found["链接/枢纽.md"] == (1, 0)
    assert found["链接/孤岛目标.md"] == (0, 1)
    assert found["链接/孤岛.md"] == (0, 0)
    assert {row["path"] for row in rows(ark_server, orphan=True)} == {
        "链接/孤岛.md", "收件箱.md", "笔记/方舟计划.md", "笔记/读书/三体.md", "raw/原文.md",
    }
    assert {row["path"] for row in rows(ark_server, orphan=False)} == {
        "链接/枢纽.md", "链接/孤岛目标.md",
    }


def test_query_notes_degrees_follow_edits_to_the_links(ark_server):
    add_notes(ark_server.vault, {"链接/甲.md": "# 甲\n", "链接/乙.md": "# 乙\n"})
    assert {row["path"]: row["in_degree"] for row in rows(ark_server)}["链接/甲.md"] == 0

    add_notes(ark_server.vault, {"链接/丙.md": "# 丙\n\n指向 [[甲]]。\n"})

    assert {row["path"]: row["in_degree"] for row in rows(ark_server)}["链接/甲.md"] == 1


def test_query_notes_sorts_by_each_column_and_ties_break_by_path(ark_server):
    """File names and titles ordered so each expectation is readable, not a codepoint puzzle."""
    add_notes(
        ark_server.vault,
        {
            "排序/1-b.md": "---\norder_pos: 2\n---\n# Bravo\n",
            "排序/2-a.md": "---\norder_pos: 1\n---\n# Alpha\n",
            "排序/3-c.md": "---\norder_pos: 3\n---\n# Charlie\n",
            "排序/4-none.md": "# Delta\n",
        },
    )

    def paths(**arguments) -> list[str]:
        return [row["path"] for row in rows(ark_server, folder="排序", **arguments)]

    assert paths() == paths(sort_by="path") == ["排序/1-b.md", "排序/2-a.md", "排序/3-c.md", "排序/4-none.md"]
    assert paths(descending=True) == ["排序/4-none.md", "排序/3-c.md", "排序/2-a.md", "排序/1-b.md"]
    assert paths(sort_by="title") == ["排序/2-a.md", "排序/1-b.md", "排序/3-c.md", "排序/4-none.md"]
    assert paths(sort_by="title", descending=True) == [
        "排序/4-none.md", "排序/3-c.md", "排序/1-b.md", "排序/2-a.md",
    ]
    assert paths(sort_by="order_pos") == ["排序/2-a.md", "排序/1-b.md", "排序/3-c.md", "排序/4-none.md"]
    # An unset position is not position zero: it sorts last in either direction.
    assert paths(sort_by="order_pos", descending=True) == [
        "排序/3-c.md", "排序/1-b.md", "排序/2-a.md", "排序/4-none.md",
    ]


def test_query_notes_sorts_by_mtime_and_in_degree(ark_server):
    vault = ark_server.vault
    (vault / "排序").mkdir()
    (vault / "排序/旧.md").write_text("# 旧\n", encoding="utf-8")
    (vault / "排序/新.md").write_text("# 新\n\n指向 [[旧]] 与 [[中]]。\n", encoding="utf-8")
    (vault / "排序/中.md").write_text("# 中\n", encoding="utf-8")
    import os
    os.utime(vault / "排序/旧.md", (1_000_000, 1_000_000))
    os.utime(vault / "排序/中.md", (2_000_000, 2_000_000))
    os.utime(vault / "排序/新.md", (3_000_000, 3_000_000))

    def paths(**arguments) -> list[str]:
        return [row["path"] for row in rows(ark_server, folder="排序", **arguments)]

    assert paths(sort_by="mtime") == ["排序/旧.md", "排序/中.md", "排序/新.md"]
    assert paths(sort_by="mtime", descending=True) == ["排序/新.md", "排序/中.md", "排序/旧.md"]
    assert paths(sort_by="in_degree", descending=True) == ["排序/中.md", "排序/旧.md", "排序/新.md"]


def test_query_notes_orders_ties_by_path_so_the_same_call_repeats_exactly(ark_server):
    for name in ("乙", "甲", "丙"):
        (ark_server.vault / f"排序-{name}.md").write_text(f"---\norder_pos: 1\n---\n# {name}\n", encoding="utf-8")

    first = [row["path"] for row in rows(ark_server, sort_by="order_pos")]
    second = [row["path"] for row in rows(ark_server, sort_by="order_pos")]

    assert first == second


def test_query_notes_limit_caps_the_rows_and_defaults_to_fifty(ark_server):
    for i in range(60):
        (ark_server.vault / f"批量/n{i:02d}.md").parent.mkdir(exist_ok=True)
        (ark_server.vault / f"批量/n{i:02d}.md").write_text(f"# {i}\n", encoding="utf-8")

    assert len(rows(ark_server, folder="批量")) == 50
    assert len(rows(ark_server, folder="批量", limit=3)) == 3
    assert len(rows(ark_server, folder="批量", limit=60)) == 60
    assert ark_server.call("query_notes", limit=0).is_error


def test_query_notes_refuses_an_unknown_sort_column(ark_server):
    result = ark_server.call("query_notes", sort_by="size")

    assert result.is_error
    assert "sort_by" in result.content[0].text


def test_a_note_with_broken_frontmatter_is_diagnosed_rather_than_breaking_the_sync(ark_server):
    """One hand-broken note must not cost the vault its index. It gets a readable `parse_error`."""
    add_notes(
        ark_server.vault,
        {
            # An unclosed flow sequence: valid Markdown, invalid YAML.
            "笔记/坏.md": "---\ntags: [读书, [科幻\nstatus: draft\n---\n# 坏\n\n正文还在。\n",
            "笔记/好.md": "---\ntags: [读书]\n---\n# 好\n\n正文。\n",
        },
    )

    found = by_path(ark_server)

    assert found["笔记/坏.md"]["parse_error"], "the broken block must be reported, not silently swallowed"
    assert "line" in found["笔记/坏.md"]["parse_error"]
    assert found["笔记/好.md"]["parse_error"] == ""
    # The rest of the vault is indexed as usual, the broken note included.
    assert found["笔记/好.md"]["tags"] == ["读书"]
    assert found["笔记/坏.md"]["title"] == "坏"
    assert ark_server.text("read", path="笔记/坏.md").startswith("---\ntags:")


def test_broken_frontmatter_still_lets_every_other_tool_work(ark_server):
    add_notes(
        ark_server.vault,
        {"笔记/坏.md": "---\ntitle: 未闭合\n---\n# 坏\n\n还有分隔符 --- 在正文里。\n\n#tag 行内标签\n"},
    )

    assert ark_server.call("search", query="分隔符").is_error is False
    assert ark_server.text("links", path="笔记/坏.md")
    assert by_path(ark_server)["笔记/坏.md"]["parse_error"] == ""  # this one is actually valid YAML


def test_frontmatter_is_read_from_a_crlf_note_written_on_windows(ark_server):
    """A note saved with CRLF line endings is not a different kind of note."""
    (ark_server.vault / "笔记/回车.md").write_bytes(
        "---\r\nsummary: 回车换行。\r\nstatus: draft\r\ntags: [读书]\r\n---\r\n# 回车\r\n\r\n正文。\r\n".encode()
    )

    row = by_path(ark_server)["笔记/回车.md"]

    assert row["summary"] == "回车换行。"
    assert row["status"] == "draft"
    assert row["tags"] == ["读书"]
    assert row["parse_error"] == ""


class Restartable:
    """`ark serve` over one temp vault that a test can stop and start again."""

    def __init__(self, tmp_path):
        from support import core_conftest

        fixtures = core_conftest()

        self.vault = fixtures.make_vault(tmp_path)
        self.port = fixtures._free_port()
        (self.vault / "ark.toml").write_text(
            f'vault = "{self.vault.as_posix()}"\n\n[core]\nlisten = "127.0.0.1:{self.port}"\n',
            encoding="utf-8",
        )
        import subprocess
        import sys

        subprocess.run(
            [sys.executable, "-m", "ark_core", "init"], cwd=self.vault, check=True, capture_output=True
        )
        self.log = tmp_path / "ark-serve.log"

    def start(self):
        import subprocess
        import sys

        from support import core_conftest

        fixtures = core_conftest()

        logfile = self.log.open("ab")
        proc = subprocess.Popen(
            [sys.executable, "-m", "ark_core", "serve"], cwd=self.vault, stdout=logfile, stderr=subprocess.STDOUT
        )
        logfile.close()
        fixtures._wait_until_listening(proc, self.port, self.log)
        return fixtures.ArkServer(
            self.vault, self.port, fixtures._read_token(self.vault), self.log, proc
        )


def test_notes_meta_rebuilds_itself_from_the_markdown_after_the_index_is_deleted(tmp_path):
    """Markdown is the only source of truth: deleting the derived database loses nothing."""
    restartable = Restartable(tmp_path)
    (restartable.vault / "笔记/综述.md").write_text(
        "---\nsummary: 摘要。\nstatus: draft\ntags: [读书]\norder_pos: 1\n---\n# 综述\n\n见 [[三体]]。\n",
        encoding="utf-8",
    )

    first = restartable.start()
    try:
        before = {row["path"]: row for row in rows(first, limit=200)}
        assert before["笔记/综述.md"]["summary"] == "摘要。"
    finally:
        first.stop()

    # The whole derived index goes: nothing else in `.ark/` is derived state worth keeping, and
    # a just-stopped server can still hold its lock file open on Windows for a moment.
    (restartable.vault / ".ark" / "index.db").unlink()

    second = restartable.start()
    try:
        after = {row["path"]: row for row in rows(second, limit=200)}
    finally:
        second.stop()

    assert after == before


def test_an_older_schema_index_rebuilds_notes_meta_rather_than_reusing_it(tmp_path):
    """A stale schema is replaced, not migrated: old rows must not survive a version bump."""
    import sqlite3

    restartable = Restartable(tmp_path)

    first = restartable.start()
    try:
        assert rows(first, limit=200)
    finally:
        first.stop()

    db = sqlite3.connect(restartable.vault / ".ark" / "index.db")
    try:
        db.execute("PRAGMA user_version = 2")
        db.execute("DELETE FROM notes_meta")  # an old index that never had this table populated
        db.commit()
    finally:
        db.close()

    second = restartable.start()
    try:
        rebuilt = {row["path"] for row in rows(second, limit=200)}
    finally:
        second.stop()

    assert rebuilt == {"笔记/方舟计划.md", "笔记/读书/三体.md", "收件箱.md", "raw/原文.md"}


