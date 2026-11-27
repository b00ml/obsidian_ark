import subprocess
import sys

import pytest
from conftest import ArkServer, _free_port, _read_token, _wait_until_listening, make_vault


def hits(ark_server, **arguments) -> list[dict]:
    """Call `search` and return its hits as plain dicts; fails the test if the tool errored."""
    result = ark_server.call("search", **arguments)
    assert not result.is_error, result.content
    return result.structured_content["result"]


def test_search_returns_path_title_snippet_and_line(ark_server):
    found = hits(ark_server, query="黑暗森林")

    assert len(found) == 1
    assert found[0]["path"] == "笔记/读书/三体.md"
    assert found[0]["title"] == "三体"
    assert found[0]["line"] == 3
    assert "黑暗森林法则" in found[0]["snippet"]


def test_search_one_and_two_character_queries_find_chinese_notes(ark_server):
    two = hits(ark_server, query="森林")
    one = hits(ark_server, query="待")

    assert [h["path"] for h in two] == ["笔记/读书/三体.md"]
    assert [h["path"] for h in one] == ["收件箱.md"]
    assert one[0]["line"] == 3


def test_search_never_returns_files_under_ark(ark_server):
    memory = ark_server.vault / "ark" / "记忆.md"
    memory.parent.mkdir()
    memory.write_text("# 记忆\n\n用户偏好：黑暗森林主题\n", encoding="utf-8")

    found = hits(ark_server, query="黑暗森林")

    assert [h["path"] for h in found] == ["笔记/读书/三体.md"]


def test_search_finds_text_added_outside_ark(ark_server):
    assert hits(ark_server, query="方舟计划")  # index is warm before the external edit
    note = ark_server.vault / "笔记/方舟计划.md"
    note.write_text(note.read_text(encoding="utf-8") + "第五行：量子纠缠实验\n", encoding="utf-8")

    found = hits(ark_server, query="量子纠缠")

    assert [(h["path"], h["line"]) for h in found] == [("笔记/方舟计划.md", 7)]


def test_search_finds_new_notes_and_forgets_deleted_ones(ark_server):
    assert hits(ark_server, query="黑暗森林")
    (ark_server.vault / "笔记/读书/三体.md").unlink()
    (ark_server.vault / "新笔记.md").write_text("# 新\n\n黑暗森林再读\n", encoding="utf-8")

    found = hits(ark_server, query="黑暗森林")

    assert [h["path"] for h in found] == ["新笔记.md"]


class RestartableServer:
    """`ark serve` on a temp vault that the test can stop and start again."""

    def __init__(self, tmp_path):
        self.vault = make_vault(tmp_path)
        port = _free_port()
        (self.vault / "ark.toml").write_text(
            f'vault = "{self.vault.as_posix()}"\n\n[core]\nlisten = "127.0.0.1:{port}"\n',
            encoding="utf-8",
        )
        subprocess.run([sys.executable, "-m", "ark_core", "init"], cwd=self.vault, check=True, capture_output=True)
        self.port = port
        self.log = tmp_path / "ark-serve.log"
        self.proc = None
        self.api = ArkServer(self.vault, port, _read_token(self.vault), self.log)

    def start(self):
        logfile = self.log.open("ab")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "ark_core", "serve"],
            cwd=self.vault,
            stdout=logfile,
            stderr=subprocess.STDOUT,
        )
        logfile.close()
        _wait_until_listening(self.proc, self.port, self.log)

    def stop(self):
        if self.proc is None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.proc = None


@pytest.fixture
def restartable(tmp_path):
    server = RestartableServer(tmp_path)
    server.start()
    try:
        yield server
    finally:
        server.stop()


def test_search_rebuilds_everything_after_the_index_is_deleted(restartable):
    assert hits(restartable.api, query="黑暗森林")
    restartable.stop()
    (restartable.vault / ".ark" / "index.db").unlink()
    restartable.start()

    assert [h["path"] for h in hits(restartable.api, query="黑暗森林")] == ["笔记/读书/三体.md"]
    assert [h["path"] for h in hits(restartable.api, query="待")] == ["收件箱.md"]
    assert [h["path"] for h in hits(restartable.api, query="里程碑")] == ["笔记/方舟计划.md"]
    assert [h["path"] for h in hits(restartable.api, query="原始素材")] == ["raw/原文.md"]


def test_an_index_written_by_an_older_schema_rebuilds_itself(restartable):
    """A derived index carries its schema version; a stale one is replaced, not migrated."""
    import sqlite3

    assert hits(restartable.api, query="黑暗森林")
    restartable.stop()
    db = sqlite3.connect(restartable.vault / ".ark" / "index.db")
    db.execute("PRAGMA user_version = 0")
    db.execute("DROP TABLE notes")
    db.execute("CREATE VIRTUAL TABLE notes USING fts5(path UNINDEXED, body, tokenize='trigram')")
    db.commit()
    db.close()
    restartable.start()

    assert [h["path"] for h in hits(restartable.api, query="黑暗森林")] == ["笔记/读书/三体.md"]
    assert [h["path"] for h in hits(restartable.api, query="待")] == ["收件箱.md"]


def test_index_is_built_at_startup_under_dot_ark(restartable):
    assert (restartable.vault / ".ark" / "index.db").is_file()


def test_a_second_search_does_not_reread_an_unchanged_note(ark_server):
    """The index syncs by mtime, so an unchanged note must not be re-read on every search.

    The stamp the index writes back has to be the one it scanned. Writing back the *old* stamp
    made every note look changed forever: each search re-read and re-inserted the whole vault,
    which stays invisible because the results are still right - only the cost is wrong.
    """
    import sqlite3

    assert hits(ark_server, query="黑暗森林")

    def stamps() -> dict[str, int]:
        db = sqlite3.connect(ark_server.vault / ".ark" / "index.db")
        try:
            return dict(db.execute("SELECT path, mtime FROM notes"))
        finally:
            db.close()

    first = stamps()
    assert hits(ark_server, query="方舟计划")
    assert stamps() == first  # nothing was rewritten for notes that did not change
    assert all(stamp for stamp in first.values())  # and the stored stamps are real, not zeros


def test_search_path_narrows_to_a_directory_or_a_note(ark_server):
    (ark_server.vault / "笔记/其他.md").write_text("# 其他\n\n黑暗森林之外\n", encoding="utf-8")
    (ark_server.vault / "笔记/读书二/三体二.md").parent.mkdir()
    (ark_server.vault / "笔记/读书二/三体二.md").write_text("# 二\n\n黑暗森林\n", encoding="utf-8")

    everywhere = hits(ark_server, query="黑暗森林")
    in_dir = hits(ark_server, query="黑暗森林", path="笔记/读书")
    in_note = hits(ark_server, query="黑暗森林", path="笔记/其他.md")

    assert len(everywhere) == 3
    assert [h["path"] for h in in_dir] == ["笔记/读书/三体.md"]  # not the sibling 笔记/读书二/
    assert [h["path"] for h in in_note] == ["笔记/其他.md"]


def test_search_path_outside_the_vault_is_a_tool_error(ark_server):
    result = ark_server.call("search", query="黑暗森林", path="../")

    assert result.is_error


def test_search_tags_narrow_by_frontmatter_and_inline_tags(ark_server):
    vault = ark_server.vault
    (vault / "a.md").write_text("---\ntags: [读书, 科幻]\n---\n# A\n\n黑暗森林\n", encoding="utf-8")
    (vault / "b.md").write_text("---\ntags:\n  - 读书\n---\n# B\n\n黑暗森林\n", encoding="utf-8")
    (vault / "c.md").write_text("# C\n\n黑暗森林 #科幻/经典 的讨论\n", encoding="utf-8")

    def paths(**kw):
        return sorted(h["path"] for h in hits(ark_server, query="黑暗森林", **kw))

    assert paths(tags=["读书"]) == ["a.md", "b.md"]
    assert paths(tags=["读书", "科幻"]) == ["a.md"]  # every given tag must be present
    assert paths(tags=["#科幻/经典"]) == ["c.md"]
    assert paths(tags=["不存在"]) == []


def test_a_two_character_term_ranks_by_field_not_by_path(ark_server):
    """The term is everything a CJK query has, so its *field* is what has to order the hits.

    A note whose title carries the term is the note being asked for; one that merely mentions
    it in a body line is not. With no relevance ordering the winner is whoever sorts first.
    """
    (ark_server.vault / "a-正文提到.md").write_text("# 甲\n\n随便写一句，提到断点就算。\n", encoding="utf-8")
    (ark_server.vault / "z-标题就是.md").write_text("# 断点续传\n\n讲怎么接着传。\n", encoding="utf-8")

    found = hits(ark_server, query="断点")

    assert [h["title"] for h in found][0] == "断点续传"


def test_a_latin_term_shorter_than_three_characters_still_ranks_by_field(ark_server):
    (ark_server.vault / "a-正文.md").write_text("# 甲\n\n顺便提到 Go 的调度。\n", encoding="utf-8")
    (ark_server.vault / "z-标题.md").write_text("# Go 调度\n\n协程由运行时调度。\n", encoding="utf-8")

    found = hits(ark_server, query="Go")

    assert [h["title"] for h in found][0] == "Go 调度"


def test_a_note_that_names_the_term_outranks_one_that_repeats_it(ark_server):
    """Repeating a term in the body must not beat naming it in the title, tag or path.

    This is what the column weights are for, and the 36-case retrieval set cannot prove it: it
    is saturated by tokenization alone and scores the same under every weighting. A body that
    says the word twenty times is a note *about something else* that happens to mention it.
    """
    (ark_server.vault / "反复.md").write_text(
        "# 年度回顾\n\n" + "这一年我反复在想检索这件事。\n" * 20, encoding="utf-8")
    (ark_server.vault / "命名.md").write_text("# 检索排序\n\n这里讨论排序权重。\n", encoding="utf-8")

    found = hits(ark_server, query="检索")

    assert [h["title"] for h in found][0] == "检索排序"


def test_a_tag_mention_outranks_a_body_that_repeats_the_term(ark_server):
    (ark_server.vault / "反复.md").write_text(
        "# 另一篇\n\n" + "记忆这个东西很奇妙。\n" * 20, encoding="utf-8")
    (ark_server.vault / "打标签.md").write_text(
        "---\ntags:\n  - 记忆\n---\n\n# 一篇笔记\n\n正文与主题无关。\n", encoding="utf-8")

    found = hits(ark_server, query="记忆")

    assert [h["title"] for h in found][0] == "一篇笔记"


def test_a_path_mention_outranks_a_body_that_repeats_the_term(ark_server):
    (ark_server.vault / "反复.md").write_text(
        "# 另一篇\n\n" + "记忆这个东西很奇妙。\n" * 20, encoding="utf-8")
    (ark_server.vault / "记忆").mkdir()
    (ark_server.vault / "记忆/归档.md").write_text("# 归档\n\n正文与主题无关。\n", encoding="utf-8")

    found = hits(ark_server, query="记忆")

    assert [h["title"] for h in found][0] == "归档"


def test_one_extra_modifier_word_does_not_empty_the_result(ark_server):
    """The note a user means is still there when the query's last word is absent from it.

    Strict `AND` is the precise stage and runs first; the point of the fallback is that a query
    which strict `AND` can only answer with nothing still returns the best partial matches.
    """
    (ark_server.vault / "写作").mkdir()
    (ark_server.vault / "写作/技术写作.md").write_text("# 技术写作\n\n把话写清楚，例子比定义多。\n", encoding="utf-8")
    (ark_server.vault / "写作/别的.md").write_text("# 别的\n\n检查清单在别处。\n", encoding="utf-8")

    found = hits(ark_server, query="技术写作 检查清单")

    assert [h["path"] for h in found][0] == "写作/技术写作.md"


def test_notes_matching_every_word_rank_above_notes_matching_some(ark_server):
    both = ark_server.vault / "两者都有.md"
    both.write_text("# 两者都有\n\n检索 排序 在这个笔记里。\n", encoding="utf-8")
    (ark_server.vault / "只有检索.md").write_text("# 只有检索\n\n检索很好。\n", encoding="utf-8")

    found = hits(ark_server, query="检索 排序")

    assert [h["path"] for h in found] == ["两者都有.md", "只有检索.md"]


def test_the_fallback_still_honours_path_and_tag_filters(ark_server):
    vault = ark_server.vault
    (vault / "a.md").write_text("---\ntags: [甲]\n---\n# A\n\n技术写作\n", encoding="utf-8")
    (vault / "b.md").write_text("---\ntags: [乙]\n---\n# B\n\n技术写作 检查清单\n", encoding="utf-8")
    (vault / "子/b2.md").parent.mkdir()
    (vault / "子/b2.md").write_text("---\ntags: [乙]\n---\n# B2\n\n技术写作 检查清单\n", encoding="utf-8")

    partial = hits(ark_server, query="技术写作 检查清单", tags=["甲"])
    narrowed = hits(ark_server, query="技术写作 检查清单", path="子")

    assert [h["path"] for h in partial] == ["a.md"]  # 乙's exact matches are filtered out, not the filter dropped
    assert [h["path"] for h in narrowed] == ["子/b2.md"]


def test_top_hits_carry_one_hop_link_pointers_without_neighbour_text(ark_server):
    """A hit tells the agent which notes are one link away, and what they are called — nothing more.

    Injecting neighbour bodies is the failure mode: a directory note would then fill the whole
    retrieval budget with text nobody asked for. The neighbours here do not match the query, so
    each one is only reachable by following the link.
    """
    vault = ark_server.vault
    (vault / "枢纽.md").write_text("# 枢纽\n\n黑暗森林的入口。见 [[甲]] 与 [[乙]]。\n", encoding="utf-8")
    (vault / "甲.md").write_text("# 甲笔记\n\n只有细节，没有那个词。\n", encoding="utf-8")
    (vault / "乙.md").write_text("# 乙笔记\n\n另一面，也没那个词。\n", encoding="utf-8")
    (vault / "丙.md").write_text("# 丙笔记\n\n指向 [[枢纽]] 的一篇。\n", encoding="utf-8")

    hit = next(h for h in hits(ark_server, query="黑暗森林") if h["path"] == "枢纽.md")

    related = {(r["path"], r["direction"]) for r in hit["related_links"]}
    assert related == {("甲.md", "out"), ("乙.md", "out"), ("丙.md", "in")}
    assert {r["path"]: r["title"] for r in hit["related_links"]}["甲.md"] == "甲笔记"
    assert "细节" not in str(hit["related_links"])  # pointers, not neighbour text


def test_link_pointers_leave_out_notes_already_in_the_results(ark_server):
    vault = ark_server.vault
    (vault / "枢纽.md").write_text("# 枢纽\n\n黑暗森林。见 [[甲]] 与 [[丙]]。\n", encoding="utf-8")
    (vault / "甲.md").write_text("# 甲笔记\n\n黑暗森林。\n", encoding="utf-8")
    (vault / "丙.md").write_text("# 丙笔记\n\n别的内容。\n", encoding="utf-8")

    found = hits(ark_server, query="黑暗森林")
    hub = next(h for h in found if h["path"] == "枢纽.md")

    assert {"枢纽.md", "甲.md"} <= {h["path"] for h in found}
    assert [r["path"] for r in hub["related_links"]] == ["丙.md"]


def test_link_pointers_follow_edits_and_appearing_notes(ark_server):
    """Pointers are as derived as the ranking: an edited link and a newly resolvable one show up."""
    vault = ark_server.vault
    (vault / "枢纽.md").write_text("# 枢纽\n\n黑暗森林。见 [[未来]].\n", encoding="utf-8")

    def pointers() -> list:
        hit = next(h for h in hits(ark_server, query="黑暗森林") if h["path"] == "枢纽.md")
        return [(r["path"], r["title"]) for r in hit["related_links"]]

    assert pointers() == []  # [[未来]] points at nothing yet
    (vault / "未来.md").write_text("# 未来笔记\n\n别的内容。\n", encoding="utf-8")
    assert pointers() == [("未来.md", "未来笔记")]
    (vault / "未来.md").unlink()
    assert pointers() == []
    (vault / "枢纽.md").write_text("# 枢纽\n\n黑暗森林。见 [[未]].\n", encoding="utf-8")
    (vault / "未.md").write_text("# 未笔记\n\n别的内容。\n", encoding="utf-8")
    assert pointers() == [("未.md", "未笔记")]


def test_search_limit_caps_the_number_of_hits(ark_server):
    for i in range(4):
        (ark_server.vault / f"n{i}.md").write_text(f"# {i}\n\n共同词汇\n", encoding="utf-8")

    assert len(hits(ark_server, query="共同词汇")) == 4
    assert len(hits(ark_server, query="共同词汇", limit=2)) == 2


def test_search_blank_query_is_a_tool_error(ark_server):
    assert ark_server.call("search", query="  ").is_error
