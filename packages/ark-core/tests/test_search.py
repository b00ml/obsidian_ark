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
