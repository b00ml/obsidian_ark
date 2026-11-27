"""`recall`: one on-demand lookup over long-term memory and notes, cut to a token budget."""

import subprocess

from test_context import MARK, ok, remember, subjects

# The budget counts a few ASCII marks ("[", "]", " ", "…") as less than a character, so a
# result's character count can sit a little above its token budget.
SLACK = 10


def recalled(server, query: str, **arguments) -> dict:
    return ok(server, "recall", query=query, **arguments)


def porcelain(vault) -> bytes:
    return subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=vault, check=True, capture_output=True).stdout


def add_notes(server, count: int) -> None:
    line = "星" * 30 + "黑暗森林" + "辰" * 30
    for i in range(count):
        server.text("write", path=f"笔记/星{i}.md", content=f"# 星{i}\n\n{line}\n", mode="create")


def size(results: list[dict], source: str) -> int:
    return sum(len(r["text"]) for r in results if r["source"] == source)


def test_recall_returns_memory_and_notes_with_source_and_status(ark_server):
    confirmed = remember(ark_server, "用户认为黑暗森林法则是三体的核心。", kind="fact", confirm=True)
    inferred = remember(ark_server, "用户可能想把黑暗森林写成读书笔记。", kind="project")

    found = recalled(ark_server, "黑暗森林")

    by_source = {r.get("id") or r["path"]: r for r in found["results"]}
    assert set(by_source) == {confirmed, inferred, "笔记/读书/三体.md"}
    assert by_source[confirmed]["source"] == "memory"
    assert by_source[confirmed]["status"] == "confirmed"
    assert by_source[confirmed]["text"] == "用户认为黑暗森林法则是三体的核心。"
    assert by_source[inferred]["status"] == "inferred"
    assert by_source[inferred]["text"] == f"{MARK} 用户可能想把黑暗森林写成读书笔记。"
    note = by_source["笔记/读书/三体.md"]
    assert note["source"] == "note"
    assert "黑暗森林" in note["text"]
    assert MARK not in note["text"]
    assert found["truncated"] is False


def test_recall_is_read_only_and_makes_no_commit(ark_server):
    remember(ark_server, "用户认为黑暗森林法则是三体的核心。")
    before = (subjects(ark_server.vault), porcelain(ark_server.vault))

    assert recalled(ark_server, "黑暗森林")["results"]

    assert (subjects(ark_server.vault), porcelain(ark_server.vault)) == before


def test_recall_leaves_out_forgotten_entries_threads_and_the_log(ark_server):
    gone = remember(ark_server, "已忘记的黑暗森林偏好。")
    ark_server.text("forget", id=gone, host="test")
    ok(ark_server, "checkpoint", thread="t", state_patch={"当前假设": "黑暗森林与断点"})

    found = recalled(ark_server, "黑暗森林")["results"]

    assert [r.get("path") for r in found] == ["笔记/读书/三体.md"]
    assert recalled(ark_server, "断点")["results"] == []
    assert recalled(ark_server, "reject")["results"] == []


def test_recall_with_a_small_budget_truncates_and_says_so(ark_server):
    remember(ark_server, "黑暗森林" + "忆" * 400)

    small = recalled(ark_server, "黑暗森林", budget=40)

    assert small["truncated"] is True
    assert 0 < sum(len(r["text"]) for r in small["results"]) <= 40 + SLACK

    roomy = recalled(ark_server, "黑暗森林")
    assert roomy["truncated"] is False
    assert any(len(r["text"]) > 400 for r in roomy["results"])


def test_recall_default_budget_is_4000_tokens(ark_server):
    for i in range(3):
        remember(ark_server, "黑暗森林" + "忆" * 1500 + str(i))

    assert recalled(ark_server, "黑暗森林")["truncated"] is True
    assert recalled(ark_server, "黑暗森林", budget=100_000)["truncated"] is False


def test_each_side_gets_half_the_budget(ark_server):
    add_notes(ark_server, 6)
    for i in range(6):
        remember(ark_server, "黑暗森林" + "忆" * 60 + str(i))

    results = recalled(ark_server, "黑暗森林", budget=200)["results"]

    assert 50 < size(results, "memory") <= 100 + SLACK
    assert 50 < size(results, "note") <= 100 + SLACK


def test_a_side_that_needs_less_than_half_leaves_the_rest_to_the_other(ark_server):
    add_notes(ark_server, 6)
    remember(ark_server, "黑暗森林偏好忆忆忆忆")

    results = recalled(ark_server, "黑暗森林", budget=200)["results"]

    assert [r["text"] for r in results if r["source"] == "memory"] == [f"{MARK} 黑暗森林偏好忆忆忆忆"]
    assert 120 < size(results, "note") <= 200 + SLACK


def test_with_no_note_matching_memory_uses_the_whole_budget(ark_server):
    for i in range(8):
        remember(ark_server, "银河系" + "忆" * 40 + str(i), confirm=True)

    results = recalled(ark_server, "银河系", budget=200)["results"]

    assert all(r["source"] == "memory" for r in results)
    assert 150 < size(results, "memory") <= 200 + SLACK


def test_with_no_memory_matching_notes_use_the_whole_budget(ark_server):
    add_notes(ark_server, 6)

    results = recalled(ark_server, "黑暗森林", budget=200)["results"]

    assert all(r["source"] == "note" for r in results)
    assert 150 < size(results, "note") <= 200 + SLACK


def test_recall_note_hits_carry_the_same_one_hop_pointers_as_search(ark_server):
    """On-demand retrieval gets the same graph guidance; it must not grow neighbour bodies."""
    (ark_server.vault / "枢纽.md").write_text("# 枢纽\n\n黑暗森林。见 [[丙]].\n", encoding="utf-8")
    (ark_server.vault / "丙.md").write_text("# 丙笔记\n\n没有那个词。\n", encoding="utf-8")

    found = recalled(ark_server, "黑暗森林")["results"]

    hub = next(r for r in found if r.get("path") == "枢纽.md")
    assert [(r["path"], r["direction"]) for r in hub["related_links"]] == [("丙.md", "out")]
    assert hub["related_links"][0]["title"] == "丙笔记"
    assert "没有那个词" not in str(hub["related_links"])


def test_recall_rejects_an_empty_query_and_a_non_positive_budget(ark_server):
    assert ark_server.call("recall", query="  ").is_error
    assert ark_server.call("recall", query="x", budget=0).is_error


def test_a_recalled_note_carries_its_summary_and_the_section_of_the_matched_line(ark_server):
    """On-demand retrieval answers the same question as `search`: is this worth opening, and where?"""
    (ark_server.vault / "长文.md").write_text(
        "---\nsummary: 一篇讲三体宇宙观的长文\n---\n# 长文\n\n## 第一节\n\n黑暗森林法则。\n",
        encoding="utf-8",
    )

    found = recalled(ark_server, "黑暗森林")["results"]

    note = next(r for r in found if r.get("path") == "长文.md")
    assert note["summary"] == "一篇讲三体宇宙观的长文"
    assert note["section"] == "长文.md > ## 第一节"


def test_a_recalled_note_without_a_summary_reports_none(ark_server):
    found = recalled(ark_server, "黑暗森林")["results"]

    note = next(r for r in found if r.get("path") == "笔记/读书/三体.md")
    assert note["summary"] is None
    assert note["section"] == "笔记/读书/三体.md > # 三体"
