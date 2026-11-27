"""The `search` hit contract: summary, section breadcrumb, score and rank.

Everything here is observed through the MCP `search` tool on a real `ark serve` plus the vault
files; no test imports ark_core internals.
"""


def hits(server, **arguments) -> list[dict]:
    """Call `search` and return its hits as plain dicts; fails the test if the tool errored."""
    result = server.call("search", **arguments)
    assert not result.is_error, result.content
    return result.structured_content["result"]


def test_every_hit_carries_a_non_negative_score_and_a_one_based_consecutive_rank(ark_server):
    for i in range(3):
        (ark_server.vault / f"n{i}.md").write_text(f"# {i}\n\n共同词汇\n", encoding="utf-8")

    found = hits(ark_server, query="共同词汇")

    assert [hit["rank"] for hit in found] == [1, 2, 3]
    assert all(isinstance(hit["score"], (int, float)) and hit["score"] >= 0 for hit in found)


def test_score_carries_the_relevance_a_title_win_is_made_of(ark_server):
    """`score` is the baseline relevance itself, not a re-derivation of the rank.

    The same term in a title is worth more than a body mention, which is exactly what the
    column weights are for; a score that did not show that would be decorative.
    """
    (ark_server.vault / "a-正文.md").write_text("# 甲\n\n随便一句，提到断点就算。\n", encoding="utf-8")
    (ark_server.vault / "z-标题.md").write_text("# 断点续传\n\n讲怎么接着传。\n", encoding="utf-8")

    by_path = {hit["path"]: hit for hit in hits(ark_server, query="断点")}

    titled = by_path["z-标题.md"]
    body_only = by_path["a-正文.md"]
    assert titled["score"] > body_only["score"]
    assert titled["rank"] < body_only["rank"]


def test_a_hit_carries_the_notes_summary_property(ark_server):
    (ark_server.vault / "带摘要.md").write_text(
        "---\nsummary: 一篇讲断点续传的笔记\n---\n# 带摘要\n\n断点续传怎么做。\n", encoding="utf-8")
    (ark_server.vault / "没摘要.md").write_text("# 没摘要\n\n断点续传的另一种说法。\n", encoding="utf-8")

    by_path = {hit["path"]: hit for hit in hits(ark_server, query="断点续传")}

    assert by_path["带摘要.md"]["summary"] == "一篇讲断点续传的笔记"
    assert by_path["没摘要.md"]["summary"] is None


def test_a_hit_names_the_section_of_the_matched_line(ark_server):
    (ark_server.vault / "长文.md").write_text(
        "# 长文\n\n开头一段。\n\n## 第一节\n\n这里讲断点续传。\n\n### 细节\n\n别的内容。\n",
        encoding="utf-8",
    )

    hit = hits(ark_server, query="断点续传")[0]

    assert hit["line"] == 7
    assert hit["section"] == "长文.md > ## 第一节"


def test_a_match_under_a_deeper_heading_names_only_the_nearest_one(ark_server):
    """The breadcrumb is the heading that *contains* the line, not the whole outline.

    Every heading above the match would name the note's shape rather than where in it to look;
    the caller needs the one place to read next.
    """
    (ark_server.vault / "深.md").write_text(
        "# 深\n\n## 第一节\n\n### 细节\n\n这里讲断点续传。\n", encoding="utf-8")

    hit = hits(ark_server, query="断点续传")[0]

    assert hit["section"] == "深.md > ### 细节"


def test_a_match_before_the_first_heading_is_just_the_path(ark_server):
    (ark_server.vault / "无题.md").write_text("断点续传写在任何标题之前。\n\n# 后来的标题\n\n别的。\n",
                                             encoding="utf-8")

    hit = hits(ark_server, query="断点续传")[0]

    assert hit["section"] == "无题.md"


def test_a_note_with_no_headings_at_all_is_just_the_path(ark_server):
    (ark_server.vault / "纯文本.md").write_text("断点续传，一行而已。\n", encoding="utf-8")

    hit = hits(ark_server, query="断点续传")[0]

    assert hit["section"] == "纯文本.md"


def test_a_hash_line_inside_a_code_fence_is_not_a_section(ark_server):
    """A fenced `# comment` is code the note quotes, not a heading of the note."""
    (ark_server.vault / "围栏.md").write_text(
        "# 围栏\n\n## 真标题\n\n```\n## 假的\n断点续传\n```\n", encoding="utf-8")

    hit = hits(ark_server, query="断点续传")[0]

    assert hit["line"] == 7
    assert hit["section"] == "围栏.md > ## 真标题"


def status_note(vault, path: str, status: str | None) -> None:
    """A note whose only difference from its siblings is the `status` line.

    The frontmatter contributes the *same number of indexed tokens* in every variant — the
    status line is two tokens (`status`, the value), and the note without one carries a
    two-word YAML comment instead. So the length penalty is identical, the raw relevance is
    identical, and `status` is the only thing left that can order these notes. The paths are
    chosen so the expected order is *not* the path order: a test that would pass by sorting
    paths proves nothing about status.
    """
    front = "---\n#aa bb\n---\n" if status is None else f"---\nstatus: {status}\n---\n"
    (vault / path).write_text(f"{front}# 说明\n\n" + "断点续传的说明。\n" * 20, encoding="utf-8")


def test_a_draft_gives_way_to_an_unmarked_note_and_a_final_one(ark_server):
    """A note that never declared a status is a finished note, not a draft.

    The three notes match the same term in the same field and score the same, so the only thing
    that can order them is `status` — and an absent status must group with the final one rather
    than being demoted along with the draft.
    """
    vault = ark_server.vault
    status_note(vault, "a-草稿.md", "draft")
    status_note(vault, "b-定稿.md", "published")
    status_note(vault, "c-未标.md", None)

    ranked = [hit["path"] for hit in hits(ark_server, query="断点续传")]

    assert ranked == ["b-定稿.md", "c-未标.md", "a-草稿.md"]


def test_an_archived_note_gives_way_to_a_final_one(ark_server):
    vault = ark_server.vault
    status_note(vault, "a-归档.md", "archived")
    status_note(vault, "z-正文.md", None)

    ranked = [hit["path"] for hit in hits(ark_server, query="断点续传")]

    assert ranked == ["z-正文.md", "a-归档.md"]


def test_an_active_note_counts_as_final(ark_server):
    vault = ark_server.vault
    status_note(vault, "a-草稿.md", "draft")
    status_note(vault, "z-进行中.md", "active")

    ranked = [hit["path"] for hit in hits(ark_server, query="断点续传")]

    assert ranked == ["z-进行中.md", "a-草稿.md"]


def test_score_is_the_baseline_relevance_and_rank_is_the_served_order(ark_server):
    """`score` and `rank` are separate tracks: only `rank` is moved by `status`.

    A score a caller can re-sort by has to mean one thing everywhere — how well the note
    matched — so two notes with the same text score the same whether one is a draft. The
    demotion lives in the order a host is told to present, which is `rank`.
    """
    vault = ark_server.vault
    status_note(vault, "a-草稿.md", "draft")
    status_note(vault, "z-未标.md", None)

    found = {hit["path"]: hit for hit in hits(ark_server, query="断点续传")}

    assert found["a-草稿.md"]["score"] == found["z-未标.md"]["score"]
    assert found["a-草稿.md"]["rank"] == 2
    assert found["z-未标.md"]["rank"] == 1


def test_two_equally_scoring_notes_are_ordered_by_path(ark_server):
    """The last word in the ordering is the path, so the same query answers the same way forever."""
    vault = ark_server.vault
    text = "# 说明\n\n星际尘埃的说明。\n"
    (vault / "b.md").write_text(text, encoding="utf-8")
    (vault / "a.md").write_text(text, encoding="utf-8")

    found = hits(ark_server, query="星际尘埃")

    assert [hit["path"] for hit in found] == ["a.md", "b.md"]
    assert found[0]["score"] == found[1]["score"]
    assert [hit["rank"] for hit in found] == [1, 2]


def test_a_draft_title_still_beats_a_final_body_mention(ark_server):
    """The demotion is gentle: it orders equal relevance, it does not overturn the field weights.

    A draft whose *title* names the term is still the note being asked for; a finished note that
    merely mentions it in a body line is not. Letting `status` decide here would trade retrieval
    quality for tidiness.
    """
    vault = ark_server.vault
    (vault / "a-草稿.md").write_text(
        "---\nstatus: draft\n---\n# 断点续传\n\n讲怎么接着传。\n", encoding="utf-8")
    (vault / "z-定稿.md").write_text(
        "---\nstatus: published\n---\n# 另一篇\n\n" + "顺带提到断点续传这个词。\n" * 20,
        encoding="utf-8")

    ranked = [hit["path"] for hit in hits(ark_server, query="断点续传")]

    assert ranked == ["a-草稿.md", "z-定稿.md"]


def test_status_never_moves_a_note_across_the_and_and_or_tiers(ark_server):
    """Every word matching outranks some words matching, whatever the statuses are.

    The two-stage query is what makes a partly-matching note a fallback rather than a
    competitor; a ranking tweak that reordered these would defeat the fallback.
    """
    vault = ark_server.vault
    (vault / "a-全中.md").write_text(
        "---\nstatus: archived\n---\n# 甲\n\n星际尘埃 的引力波。\n", encoding="utf-8")
    (vault / "z-半中.md").write_text(
        "---\nstatus: published\n---\n# 乙\n\n星际尘埃 只有一半。\n", encoding="utf-8")

    ranked = [hit["path"] for hit in hits(ark_server, query="星际尘埃 引力波")]

    assert ranked == ["a-全中.md", "z-半中.md"]


def test_the_index_still_keeps_one_row_per_note(ark_server):
    """The retrieval shape is not up for negotiation: chunking would change every ranking.

    The ticket forbids a per-note chunk index precisely because the score contract has to stay
    comparable with the recorded offline baseline. The observable consequence of one row per
    note is that a note matching a term on many lines is still one hit at one path.
    """
    import sqlite3

    (ark_server.vault / "多行.md").write_text(
        "# 多行\n\n" + "星际尘埃\n" * 5 + "另一段。\n星际尘埃 又出现。\n", encoding="utf-8")
    assert hits(ark_server, query="星际尘埃")

    db = sqlite3.connect(ark_server.vault / ".ark" / "index.db")
    try:
        rows = db.execute("SELECT COUNT(*) FROM notes WHERE path = ?", ("多行.md",)).fetchone()[0]
    finally:
        db.close()

    assert rows == 1
    found = hits(ark_server, query="星际尘埃")
    assert [hit["path"] for hit in found].count("多行.md") == 1
