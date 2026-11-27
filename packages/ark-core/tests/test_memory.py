"""Long-term memory tools, observed through tool results, `ark/` files and `git log`."""

import json
import re
import subprocess

ID_RE = re.compile(r"m-\d{8}-[a-z0-9]{4}")


def git(vault, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def subjects(vault) -> list[str]:
    """Commit subjects, newest first."""
    return git(vault, "log", "--format=%s").splitlines()


def remember(ark_server, text="用户偏好先看结论，再看细节。", kind="preference", **extra) -> str:
    """Call `remember` and return the id Core generated, found in the tool result."""
    reply = ark_server.text("remember", text=text, kind=kind, **extra)
    found = ID_RE.search(reply)
    assert found, reply
    return found.group()


def entry_file(vault, memory_id: str):
    return vault / "ark" / "memory" / f"{memory_id}.md"


def frontmatter(vault, memory_id: str) -> dict[str, str]:
    """Top-level `key: value` lines of an entry's frontmatter; JSON-quoted values are decoded."""
    text = entry_file(vault, memory_id).read_text(encoding="utf-8")
    block = text.split("---\n")[1]
    fields = {}
    for line in block.splitlines():
        key, _, value = line.partition(": ")
        fields[key] = json.loads(value) if value.startswith('"') else value
    return fields


def feedback(vault) -> list[dict]:
    path = vault / "ark" / "feedback.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_remember_creates_an_inferred_entry_in_one_commit(ark_server):
    before = len(subjects(ark_server.vault))

    memory_id = remember(
        ark_server, quote="我更喜欢先看结论", source="本次对话", host="claude-code"
    )

    fields = frontmatter(ark_server.vault, memory_id)
    assert fields["id"] == memory_id
    assert fields["status"] == "inferred"
    assert fields["kind"] == "preference"
    assert fields["quote"] == "我更喜欢先看结论"
    assert fields["source"] == "本次对话"
    assert fields["host"] == "claude-code"
    assert fields["created"] == fields["updated"]
    assert "supersedes" not in fields
    assert entry_file(ark_server.vault, memory_id).read_text(encoding="utf-8").endswith("---\n用户偏好先看结论，再看细节。\n")
    assert subjects(ark_server.vault)[0] == f"ark(claude-code): remember {memory_id}"
    assert len(subjects(ark_server.vault)) == before + 1


def test_remember_has_no_parameter_that_writes_confirmed(ark_server):
    tool = next(t for t in ark_server.tools() if t.name == "remember")

    assert "status" not in tool.input_schema["properties"]
    assert "confirmed" not in json.dumps(tool.input_schema)


def test_remember_with_supersedes_makes_a_candidate_and_leaves_the_original(ark_server):
    old = remember(ark_server, text="用户喜欢长文。")
    old_text = entry_file(ark_server.vault, old).read_text(encoding="utf-8")

    new = remember(ark_server, text="用户喜欢短文。", supersedes=old)

    assert frontmatter(ark_server.vault, new)["supersedes"] == old
    assert frontmatter(ark_server.vault, new)["status"] == "inferred"
    assert entry_file(ark_server.vault, old).read_text(encoding="utf-8") == old_text


def test_remember_with_unknown_supersedes_is_refused_without_commit(ark_server):
    log = subjects(ark_server.vault)

    result = ark_server.call("remember", text="x", kind="fact", supersedes="m-20200101-zzzz")

    assert result.is_error
    assert subjects(ark_server.vault) == log
    assert not (ark_server.vault / "ark").exists()


def listed(ark_server, **arguments) -> list[dict]:
    result = ark_server.call("search_memory", **arguments)
    assert not result.is_error, result.content
    return result.structured_content["result"]


def test_search_memory_filters_by_query_status_and_kind_and_returns_full_text(ark_server):
    a = remember(ark_server, text="用户偏好先看结论。", kind="preference")
    b = remember(ark_server, text="用户在杭州工作，偏好咖啡。", kind="fact")

    by_query = listed(ark_server, query="杭州")
    by_kind = listed(ark_server, kind="preference")
    by_status = listed(ark_server, status="confirmed")

    assert [h["id"] for h in by_query] == [b]
    assert by_query[0]["status"] == "inferred"
    assert "用户在杭州工作，偏好咖啡。" in by_query[0]["content"]
    assert [h["id"] for h in by_kind] == [a]
    assert by_status == []


def test_search_memory_finds_a_two_character_chinese_term_and_ranks_by_relevance(ark_server):
    """The memory table shares the notes index, so it must not keep the trigram blind spot.

    A `LIKE` scan answered this with an unordered table, which turns "which entry is about 咖啡"
    into "whichever row came first".
    """
    coffee = remember(ark_server, text="用户偏好咖啡。", kind="preference")
    deeper = remember(ark_server, text="用户偏好咖啡，也偏好深夜工作，晚上十点后效率最高。", kind="preference")
    remember(ark_server, text="用户在杭州工作。", kind="fact")

    by_two = listed(ark_server, query="咖啡")
    by_word = listed(ark_server, query="咖啡 深夜")

    assert {h["id"] for h in by_two} == {coffee, deeper}
    assert [h["id"] for h in by_word] == [deeper, coffee]  # matching both words outranks matching one


def test_search_memory_without_query_lists_newest_update_first(ark_server):
    first = remember(ark_server, text="第一条。")
    second = remember(ark_server, text="第二条。")
    third = remember(ark_server, text="第三条。")

    assert [h["id"] for h in listed(ark_server)] == [third, second, first]
    assert [h["id"] for h in listed(ark_server, limit=2)] == [third, second]


def test_confirm_sets_confirmed_and_logs_via_in_the_same_commit(ark_server):
    memory_id = remember(ark_server, host="claude-code")
    before = len(subjects(ark_server.vault))

    ark_server.text("confirm", id=memory_id, host="dsh")

    assert frontmatter(ark_server.vault, memory_id)["status"] == "confirmed"
    rows = feedback(ark_server.vault)
    assert len(rows) == 1
    assert rows[0]["id"] == memory_id
    assert rows[0]["action"] == "confirm"
    assert rows[0]["via"] == "dsh"
    assert rows[0]["before"]["status"] == "inferred"
    assert rows[0]["after"]["status"] == "confirmed"
    assert rows[0]["ts"]
    assert subjects(ark_server.vault)[0] == f"ark(dsh): confirm {memory_id}"
    assert len(subjects(ark_server.vault)) == before + 1
    changed = set(git(ark_server.vault, "show", "--name-only", "--format=", "HEAD").splitlines())
    assert changed == {f"ark/memory/{memory_id}.md", "ark/feedback.jsonl"}


def test_confirm_of_a_replacement_candidate_deletes_the_old_entry_in_the_same_commit(ark_server):
    old = remember(ark_server, text="用户喜欢长文。")
    ark_server.text("confirm", id=old)
    new = remember(ark_server, text="用户喜欢短文。", supersedes=old)
    assert entry_file(ark_server.vault, old).exists()  # still in force before confirmation
    assert [h["id"] for h in listed(ark_server, status="confirmed")] == [old]
    before = len(subjects(ark_server.vault))

    ark_server.text("confirm", id=new, host="obsidian")

    assert not entry_file(ark_server.vault, old).exists()
    assert frontmatter(ark_server.vault, new)["status"] == "confirmed"
    assert frontmatter(ark_server.vault, new)["supersedes"] == old
    assert [h["id"] for h in listed(ark_server, status="confirmed")] == [new]
    assert len(subjects(ark_server.vault)) == before + 1


def test_confirm_of_a_missing_or_already_confirmed_entry_is_refused_without_commit(ark_server):
    memory_id = remember(ark_server)
    ark_server.text("confirm", id=memory_id)
    log = subjects(ark_server.vault)

    again = ark_server.call("confirm", id=memory_id)
    missing = ark_server.call("confirm", id="m-20200101-zzzz")

    assert again.is_error and missing.is_error
    assert subjects(ark_server.vault) == log
    assert len(feedback(ark_server.vault)) == 1


def test_edit_changes_text_in_place_and_keeps_status(ark_server):
    memory_id = remember(ark_server, text="用户喜欢长文。")
    ark_server.text("confirm", id=memory_id)

    ark_server.text("edit", id=memory_id, text="用户喜欢短文。", host="obsidian")

    assert frontmatter(ark_server.vault, memory_id)["status"] == "confirmed"
    assert [h["content"].endswith("用户喜欢短文。\n") for h in listed(ark_server)] == [True]
    row = feedback(ark_server.vault)[-1]
    assert (row["action"], row["via"]) == ("edit", "obsidian")
    assert row["before"]["text"] == "用户喜欢长文。"
    assert row["after"]["text"] == "用户喜欢短文。"
    assert subjects(ark_server.vault)[0] == f"ark(obsidian): edit {memory_id}"


def test_edit_status_inferred_downgrades_and_is_logged(ark_server):
    memory_id = remember(ark_server)
    ark_server.text("confirm", id=memory_id)

    ark_server.text("edit", id=memory_id, status="inferred", host="dsh")

    assert frontmatter(ark_server.vault, memory_id)["status"] == "inferred"
    row = feedback(ark_server.vault)[-1]
    assert row["action"] == "downgrade"
    assert row["before"]["status"] == "confirmed"
    assert row["after"]["status"] == "inferred"
    assert subjects(ark_server.vault)[0] == f"ark(dsh): edit {memory_id}"


def test_edit_refuses_confirmed_status_and_no_op_edits_without_commit(ark_server):
    memory_id = remember(ark_server, text="原文。")
    log = subjects(ark_server.vault)

    results = [
        ark_server.call("edit", id=memory_id, status="confirmed"),
        ark_server.call("edit", id=memory_id, status="bogus"),
        ark_server.call("edit", id=memory_id),
        ark_server.call("edit", id=memory_id, text="原文。"),
        ark_server.call("edit", id=memory_id, text="  "),
        ark_server.call("edit", id="m-20200101-zzzz", text="x"),
    ]

    assert all(r.is_error for r in results)
    assert subjects(ark_server.vault) == log
    assert feedback(ark_server.vault) == []


def test_forget_deletes_the_entry_and_says_copies_are_not_erased(ark_server):
    memory_id = remember(ark_server, text="待删除。")

    reply = ark_server.text("forget", id=memory_id, host="claude-code")

    assert not entry_file(ark_server.vault, memory_id).exists()
    assert listed(ark_server) == []
    assert "git history" in reply and "feedback.jsonl" in reply and "not erased" in reply
    row = feedback(ark_server.vault)[-1]
    assert (row["action"], row["via"]) == ("reject", "claude-code")
    assert row["before"]["text"] == "待删除。"
    assert row["after"] is None
    assert subjects(ark_server.vault)[0] == f"ark(claude-code): forget {memory_id}"
    assert ark_server.call("forget", id=memory_id).is_error


def test_undo_of_confirm_and_of_forget_restores_entry_and_log_together(ark_server):
    memory_id = remember(ark_server, text="可撤销。")
    ark_server.text("confirm", id=memory_id)

    ark_server.text("undo", commit=git(ark_server.vault, "rev-parse", "HEAD"))

    assert frontmatter(ark_server.vault, memory_id)["status"] == "inferred"
    assert feedback(ark_server.vault) == []

    ark_server.text("forget", id=memory_id)
    ark_server.text("undo", commit=git(ark_server.vault, "rev-parse", "HEAD"))

    assert [h["id"] for h in listed(ark_server)] == [memory_id]
    assert [r["action"] for r in feedback(ark_server.vault)] == []


BAD_IDS = [
    "../../ark.toml",
    "..\\..\\ark.toml",
    "m-20261028-a1b2/../../../ark.toml",
    "m-20261028-a1b2.md",
    ".m-20261028-a1b2",
    "M-20261028-A1B2",
    "m-20261028-a1b2\n",
    "",
    "foo",
]


def test_out_of_range_ids_are_refused_without_commit_or_new_files(ark_server):
    vault = ark_server.vault
    log = subjects(vault)
    files = sorted(p.relative_to(vault).as_posix() for p in vault.rglob("*") if ".git" not in p.parts)

    for bad in BAD_IDS:
        results = [
            ark_server.call("confirm", id=bad),
            ark_server.call("edit", id=bad, text="x"),
            ark_server.call("forget", id=bad),
            ark_server.call("remember", text="x", kind="fact", supersedes=bad),
        ]
        assert all(r.is_error for r in results), bad

    assert subjects(vault) == log
    assert sorted(p.relative_to(vault).as_posix() for p in vault.rglob("*") if ".git" not in p.parts) == files


def test_search_and_generic_file_tools_never_reach_memory_or_the_log(ark_server):
    memory_id = remember(ark_server, text="独特词汇萤火虫协议。")
    ark_server.text("confirm", id=memory_id)

    for query in ["萤火虫协议", "confirm", memory_id, "reject"]:
        hits = ark_server.call("search", query=query)
        assert not hits.is_error
        assert hits.structured_content["result"] == [], query
    assert ark_server.call("read", path=f"ark/memory/{memory_id}.md").is_error
    assert ark_server.call("read", path="ark/feedback.jsonl").is_error
    assert ark_server.call("write", path=f"ark/memory/{memory_id}.md", content="x", mode="overwrite").is_error


def test_a_host_with_a_newline_is_refused_by_every_write_tool(ark_server):
    memory_id = remember(ark_server)
    log = subjects(ark_server.vault)
    bad = "dsh\nsneaky"

    results = [
        ark_server.call("remember", text="x", kind="fact", host=bad),
        ark_server.call("confirm", id=memory_id, host=bad),
        ark_server.call("edit", id=memory_id, text="y", host=bad),
        ark_server.call("forget", id=memory_id, host=bad),
    ]

    assert all(r.is_error for r in results)
    assert subjects(ark_server.vault) == log
    assert feedback(ark_server.vault) == []


def test_concurrent_remembers_each_get_their_own_entry_and_commit(ark_server):
    from concurrent.futures import ThreadPoolExecutor

    before = len(subjects(ark_server.vault))
    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(lambda n: ark_server.text("remember", text=f"第{n}条", kind="fact"), range(8)))

    ids = {ID_RE.search(r).group() for r in replies}
    assert len(ids) == 8
    assert len(subjects(ark_server.vault)) == before + 8
