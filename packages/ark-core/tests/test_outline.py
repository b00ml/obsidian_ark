"""`outline`, observed through the tool result and the vault file it describes.

The expected values come from the note's own bytes (`hashlib`) and from its lines, never from
ark_core internals: the promise is about what a host is told, not about how it was computed.
"""

import hashlib
import json


def outline(ark_server, path: str) -> dict:
    return json.loads(ark_server.text("outline", path=path))


def note_text(ark_server, rel: str) -> str:
    return (ark_server.vault / rel).read_text(encoding="utf-8")


def test_outline_reports_the_structure_of_a_note(ark_server):
    rel = "笔记/方舟计划.md"
    text = note_text(ark_server, rel)

    answer = outline(ark_server, rel)

    assert answer["path"] == rel
    assert answer["total_lines"] == len(text.splitlines())
    assert answer["content_hash"] == hashlib.sha256((ark_server.vault / rel).read_bytes()).hexdigest()
    assert answer["headings"] == [
        {"level": 1, "title": "方舟计划", "start_line": 1, "end_line": 6, "char_count": len(text)},
    ]


WITH_FRONTMATTER = (
    "---\n"
    "title: 方舟计划\n"
    "summary: 三月启动的方舟计划总览\n"
    "tags:\n"
    "  - 项目\n"
    "created: 2026-11-01\n"
    "---\n"
    "# 方舟计划\n\n第一段。\n"
)


def test_outline_reports_the_frontmatter_keys_and_the_string_summary(ark_server):
    ark_server.text("write", path="笔记/带摘要.md", content=WITH_FRONTMATTER, mode="create")

    answer = outline(ark_server, "笔记/带摘要.md")

    # Top-level keys only, in the order the note declares them; `tags:`' items are not keys.
    assert answer["frontmatter_keys"] == ["title", "summary", "tags", "created"]
    assert answer["summary"] == "三月启动的方舟计划总览"
    assert answer["total_lines"] == len(WITH_FRONTMATTER.splitlines())
    # The heading tree is the body's, not the frontmatter's.
    assert answer["headings"] == [
        {
            "level": 1,
            "title": "方舟计划",
            "start_line": 8,
            "end_line": 10,
            "char_count": len("# 方舟计划\n\n第一段。\n"),
        }
    ]


def test_outline_reports_no_summary_when_the_note_has_none(ark_server):
    answer = outline(ark_server, "笔记/方舟计划.md")

    assert answer["frontmatter_keys"] == []
    assert answer["summary"] is None


FENCED = (
    "# 计划\n\n"  # 1-2
    "```sh\n"  # 3
    "# 这是注释，不是标题\n"  # 4
    "echo hi\n"  # 5
    "```\n"  # 6
    "## 目标\n\n"  # 7-8
    "   ~~~\n"  # 9 (indented fence still opens one)
    "## 也不是标题\n"  # 10
    "   ~~~\n"  # 11
    "### 细节\n\n"  # 12-13
    "正文。\n"  # 14
)


def test_outline_skips_hash_lines_inside_code_fences(ark_server):
    ark_server.text("write", path="笔记/围栏.md", content=FENCED, mode="create")

    answer = outline(ark_server, "笔记/围栏.md")

    assert [(h["level"], h["title"]) for h in answer["headings"]] == [
        (1, "计划"),
        (2, "目标"),
        (3, "细节"),
    ]
    # A section runs to the next heading of its level *or higher*, subsections included - which is
    # the range `read(range=...)` needs to see the whole section. Only same-or-higher ends one,
    # so here every section reaches the end of the note.
    assert [(h["start_line"], h["end_line"]) for h in answer["headings"]] == [
        (1, 14),
        (7, 14),
        (12, 14),
    ]
    # `char_count` counts the section's own lines and nothing after them.
    lines = FENCED.splitlines(keepends=True)
    assert answer["headings"][0]["char_count"] == len(FENCED)
    assert answer["headings"][2]["char_count"] == len("".join(lines[11:14]))
    # And the last section's range really is its own lines, not the fenced lines above it.
    assert lines[answer["headings"][2]["start_line"] - 1] == "### 细节\n"


def test_outline_still_describes_a_note_whose_frontmatter_is_broken(ark_server):
    # A block that is never closed, and a garbage line: neither stops the heading tree.
    text = "---\ntitle: 坏掉的头\n这不是一个键值行\n# 标题一\n\n## 标题二\n\n正文。\n"
    ark_server.text("write", path="笔记/坏头.md", content=text, mode="create")

    answer = outline(ark_server, "笔记/坏头.md")

    assert answer["total_lines"] == len(text.splitlines())
    assert answer["headings"], "a broken frontmatter must not hide the heading tree"
    assert [h["title"] for h in answer["headings"]] == ["标题一", "标题二"]


def test_outline_reports_no_summary_for_a_summary_that_is_not_a_string(ark_server):
    for index, value in enumerate(["[甲, 乙]", "{a: 1}", "|", "~", "null", ""]):
        text = f"---\nsummary: {value}\n---\n# 笔记{index}\n"
        ark_server.text("write", path=f"笔记/非串{index}.md", content=text, mode="create")

        answer = outline(ark_server, f"笔记/非串{index}.md")

        assert answer["summary"] is None, value
        assert answer["frontmatter_keys"] == ["summary"], value


def test_outline_and_query_notes_never_disagree_about_a_notes_summary(ark_server):
    """Two readers of the same property must not hold two opinions about it.

    `outline` and `query_notes`/`search` answer the same question from the same note. A YAML value
    that is not text is "no summary" in both, and a real string keeps its text in both — including
    one that merely starts with a YAML indicator (`-`, `>`, `&`), which a hand-rolled reader used
    to mistake for an empty value.
    """
    for index, value in enumerate(["123", "true", "- 不是列表而是一句话", "> 引用式的普通文字"]):
        rel = f"笔记/一致{index}.md"
        ark_server.text("write", path=rel, content=f"---\nsummary: {value}\n---\n# 笔记{index}\n", mode="create")

        from_outline = outline(ark_server, rel)["summary"]
        rows = ark_server.call("query_notes", folder="笔记")
        assert not rows.is_error, rows.content
        from_query = next(
            row["summary"] for row in rows.structured_content["result"] if row["path"] == rel
        )

        assert from_outline == (from_query or None), value


# --- the loop the tool exists for: outline -> read(range) -> patch(edits) ------------------

LONG_NOTE = "".join(
    f"## 第 {section} 节\n\n" + "".join(f"第 {section} 节的第 {line} 行。\n" for line in range(1, 26)) + "\n"
    for section in range(1, 13)
)


def test_outline_then_read_a_range_then_a_batch_patch_closes_the_loop(ark_server):
    """A long note navigated without reading it whole, then edited in three places at once."""
    ark_server.text("write", path="笔记/长文.md", content=LONG_NOTE, mode="create")

    shape = outline(ark_server, "笔记/长文.md")
    assert shape["total_lines"] > 300
    middle = next(h for h in shape["headings"] if h["title"] == "第 5 节")

    window = ark_server.text("read", path="笔记/长文.md", range=[middle["start_line"], middle["end_line"]])
    assert "第 5 节的第 1 行。" in window and "第 6 节" not in window

    ends = [f"第 {n} 节的第 25 行。" for n in (2, 7, 12)]
    ark_server.text(
        "patch",
        path="笔记/长文.md",
        edits=[{"find": text, "replace": text.replace("行。", "行：已归档。")} for text in ends],
        expected_hash=shape["content_hash"],
    )

    text = note_text(ark_server, "笔记/长文.md")
    for end in ends:
        assert end.replace("行。", "行：已归档。") in text
    # Nothing else moved: the batch is the only difference from what `outline` described.
    assert text.count("行：已归档。") == 3