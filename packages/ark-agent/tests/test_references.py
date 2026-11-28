"""Note reference extraction from settled read-only receipts (`ark.references` source data)."""

import json

from ark_agent.references import extract_references, reference_tool_of


def hit(path: str, title: str | None = None, section: str | None = None, **extra) -> dict:
    """One `search`-shaped hit row, with the fields Core actually publishes."""
    row = {"path": path, "snippet": "片段", "line": 3, "summary": None, "score": 1.0, "rank": 1, "related_links": []}
    if title is not None:
        row["title"] = title
    if section is not None:
        row["section"] = section
    row.update(extra)
    return row


def test_a_search_receipt_is_a_row_of_documents_and_dedupes_by_path():
    """A note matched on two lines reaches the agent as two hits; the note is one reference."""
    receipt = "\n".join(
        json.dumps(row, ensure_ascii=False)
        for row in [
            hit("笔记/方舟计划.md", "方舟计划", "笔记/方舟计划.md > ## 背景"),
            hit("笔记/日志.md", "日志", "笔记/日志.md > ## 记录"),
            hit("笔记/方舟计划.md", "方舟计划", "笔记/方舟计划.md > ## 结论"),
        ]
    )

    refs = extract_references("mcp__ark-core__search", {"query": "方舟计划"}, receipt)

    assert refs == [
        {"path": "笔记/方舟计划.md", "title": "方舟计划", "section": "笔记/方舟计划.md > ## 背景"},
        {"path": "笔记/日志.md", "title": "日志", "section": "笔记/日志.md > ## 记录"},
    ]


def test_a_recall_receipt_skips_memory_rows_and_keeps_note_rows():
    receipt = json.dumps(
        {
            "results": [
                {"source": "memory", "id": "m-1", "status": "confirmed", "kind": "preference", "text": "偏好"},
                {
                    "source": "note",
                    "path": "笔记/方舟计划.md",
                    "status": "note",
                    "title": "方舟计划",
                    "text": "片段",
                    "summary": None,
                    "section": "笔记/方舟计划.md > ## 背景",
                    "related_links": [],
                },
            ],
            "truncated": False,
        },
        ensure_ascii=False,
    )

    assert extract_references("mcp__ark-core__recall", {"query": "方舟"}, receipt) == [
        {"path": "笔记/方舟计划.md", "title": "方舟计划", "section": "笔记/方舟计划.md > ## 背景"}
    ]


def test_a_query_notes_receipt_is_the_same_row_shape():
    receipt = "\n".join(
        json.dumps(row, ensure_ascii=False)
        for row in [
            {"path": "笔记/a.md", "title": "A", "folder": "笔记", "summary": None, "status": "", "tags_json": "[]"},
            {"path": "笔记/b.md", "title": "B", "folder": "笔记", "summary": "一句话", "status": "draft"},
        ]
    )

    assert extract_references("mcp__ark-core__query_notes", {}, receipt) == [
        {"path": "笔记/a.md", "title": "A"},
        {"path": "笔记/b.md", "title": "B", },
    ]


def test_an_outline_receipt_names_its_note():
    receipt = json.dumps(
        {"path": "笔记/方舟计划.md", "total_lines": 319, "content_hash": "9f2c", "frontmatter_keys": [], "summary": None, "headings": []},
        ensure_ascii=False,
    )

    assert extract_references("mcp__ark-core__outline", {"path": "笔记/方舟计划.md"}, receipt) == [
        {"path": "笔记/方舟计划.md"}
    ]


def test_a_read_names_its_note_through_the_arguments():
    assert extract_references("mcp__ark-core__read", {"path": "笔记/方舟计划.md"}, "第 1 行\n第 2 行") == [
        {"path": "笔记/方舟计划.md"}
    ]
    assert extract_references("mcp__ark-core__read", {}, "正文") == []
    assert extract_references("mcp__ark-core__read", {"path": "  "}, "正文") == []


def test_a_receipt_that_cannot_be_parsed_names_no_notes():
    assert extract_references("mcp__ark-core__search", {}, "不是 JSON 的回执") == []
    assert extract_references("mcp__ark-core__search", {}, "") == []


def test_rows_without_a_usable_path_are_skipped():
    receipt = "\n".join(
        json.dumps(row, ensure_ascii=False) for row in [{"title": "没有路径"}, {"path": ""}, {"path": "笔记/有.md"}]
    )

    assert extract_references("mcp__ark-core__search", {}, receipt) == [{"path": "笔记/有.md"}]


def test_a_capped_envelope_with_its_marker_item_still_yields_its_hits():
    receipt = "\n".join(
        json.dumps(row, ensure_ascii=False)
        for row in [hit("笔记/a.md", "A"), {"_omitted": {"omitted": 5, "total": 6}}]
    )

    assert extract_references("mcp__ark-core__search", {}, receipt) == [{"path": "笔记/a.md", "title": "A"}]


def test_the_short_tool_name_comes_from_the_trusted_prefix():
    assert reference_tool_of("mcp__ark-core__search") == "search"
    assert reference_tool_of("mcp__ext__search") == "search"
    assert reference_tool_of("read") == "read"
