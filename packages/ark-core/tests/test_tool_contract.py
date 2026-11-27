"""The trusted tool contract published by `ark serve`, and `read`'s line-navigation metadata.

Every published tool states its authoritative `(side_effect, group)` in `_meta.ark`; a host
reads those two fields instead of guessing from a tool's name. `read` keeps its body as pure
Markdown and carries the navigation numbers in `CallToolResult._meta`.
"""

import pytest

SIDE_EFFECTS = {"read", "vault_write", "external_write"}
NAVIGATION_KEYS = ("path", "total_lines", "shown_range")


def contract_of(tool) -> dict:
    assert tool.meta, f"{tool.name} publishes no _meta"
    declared = tool.meta.get("ark")
    assert isinstance(declared, dict), f"{tool.name} publishes no _meta.ark: {tool.meta!r}"
    assert set(declared) == {"side_effect", "group"}, declared
    return declared


def navigation(result) -> dict:
    """`read`'s own `_meta` keys; the transport adds its own, which are not the tool's contract."""
    return {key: result.meta[key] for key in NAVIGATION_KEYS}


def test_every_published_tool_declares_side_effect_and_group(ark_server):
    tools = ark_server.tools()

    assert tools
    declared = {tool.name: contract_of(tool) for tool in tools}

    assert {name for name, c in declared.items() if c["side_effect"] not in SIDE_EFFECTS} == set()
    assert {c["group"] for c in declared.values()} == {"core"}


def test_core_tools_separate_reading_from_writing_the_vault(ark_server):
    declared = {tool.name: contract_of(tool) for tool in ark_server.tools()}

    assert {name for name, c in declared.items() if c["side_effect"] == "read"} >= {
        "read",
        "search",
        "links",
        "history",
        "recall",
        "search_memory",
        "threads",
        "resume",
    }
    assert {name for name, c in declared.items() if c["side_effect"] == "vault_write"} == {
        "write",
        "patch",
        "set_props",
        "move",
        "undo",
        "remember",
        "confirm",
        "edit",
        "forget",
        "checkpoint",
    }


def test_read_body_stays_pure_markdown_and_meta_carries_the_whole_file(ark_server):
    note = ark_server.vault / "笔记/方舟计划.md"

    result = ark_server.call("read", path="笔记/方舟计划.md")

    assert result.content[0].text == note.read_text(encoding="utf-8")
    assert navigation(result) == {"path": "笔记/方舟计划.md", "total_lines": 6, "shown_range": [1, 6]}


def test_read_meta_reports_the_shown_range_inside_the_whole_file(ark_server):
    result = ark_server.call("read", path="笔记/方舟计划.md", range=[3, 4])

    assert result.content[0].text == "第一行：目标\n第二行：范围\n"
    assert navigation(result) == {"path": "笔记/方舟计划.md", "total_lines": 6, "shown_range": [3, 4]}


def test_read_of_an_empty_file_reports_no_lines(ark_server):
    (ark_server.vault / "空.md").write_text("", encoding="utf-8")

    result = ark_server.call("read", path="空.md")

    assert result.content[0].text == ""
    assert navigation(result) == {"path": "空.md", "total_lines": 0, "shown_range": [1, 0]}


def test_read_range_past_the_last_line_reports_what_it_showed(ark_server):
    result = ark_server.call("read", path="笔记/方舟计划.md", range=[4, 40])

    assert result.content[0].text == "第二行：范围\n第三行：风险\n第四行：里程碑\n"
    assert navigation(result) == {"path": "笔记/方舟计划.md", "total_lines": 6, "shown_range": [4, 6]}


def test_read_without_a_trailing_newline_keeps_the_body_identical(ark_server):
    (ark_server.vault / "无尾换行.md").write_text("甲\n乙", encoding="utf-8")

    result = ark_server.call("read", path="无尾换行.md")

    assert result.content[0].text == "甲\n乙"
    assert navigation(result) == {"path": "无尾换行.md", "total_lines": 2, "shown_range": [1, 2]}


def test_read_frontmatter_reaches_the_caller_unchanged(ark_server):
    """The Obsidian plugin parses frontmatter out of this exact text; a header note breaks it."""
    text = "---\ntopics:\n  - 环境\n---\n正文第一行\n"
    (ark_server.vault / "设置.md").write_text(text, encoding="utf-8")

    result = ark_server.call("read", path="设置.md")

    assert result.content[0].text == text
    assert navigation(result)["total_lines"] == 5


@pytest.mark.parametrize("bad_range", [[0, 2], [3, 2], [-1, 2]])
def test_read_rejects_an_impossible_range_with_the_usable_one(ark_server, bad_range):
    result = ark_server.call("read", path="笔记/方舟计划.md", range=bad_range)

    assert result.is_error
    assert "1 <= start <= end" in result.content[0].text
    assert "6" in result.content[0].text.split(";")[-1]  # names the note's last line to retry with
