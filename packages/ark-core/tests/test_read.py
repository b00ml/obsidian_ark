import pytest


def test_read_returns_whole_note(ark_server):
    text = ark_server.text("read", path="笔记/方舟计划.md")

    assert text == (ark_server.vault / "笔记/方舟计划.md").read_text(encoding="utf-8")


def test_read_line_range_is_one_based_and_inclusive(ark_server):
    text = ark_server.text("read", path="笔记/方舟计划.md", range=[3, 4])

    assert text == "第一行：目标\n第二行：范围\n"


def test_read_missing_note_is_a_tool_error(ark_server):
    result = ark_server.call("read", path="笔记/不存在.md")

    assert result.is_error


def test_read_error_names_the_missing_note(ark_server):
    result = ark_server.call("read", path="笔记/不存在.md")

    assert "笔记/不存在.md" in result.content[0].text


@pytest.mark.parametrize("bad_range", [[0, 2], [3, 2], [-1, 2]])
def test_read_invalid_range_is_a_tool_error(ark_server, bad_range):
    result = ark_server.call("read", path="笔记/方舟计划.md", range=bad_range)

    assert result.is_error
