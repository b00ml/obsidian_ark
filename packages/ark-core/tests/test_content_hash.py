"""Ticket 01: `read` exposes a content hash, and writes can require it (`expected_hash`).

Observed only through the tool surface, the vault files and `git log`. The hash's definition is
SHA-256 of the file's raw bytes, so the expected values come from `hashlib` over the file itself.
"""

import hashlib
import subprocess


def git(vault, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def subjects(vault) -> list[str]:
    """Commit subjects, newest first."""
    return git(vault, "log", "--format=%s").splitlines()


def read(vault, rel: str) -> str:
    return (vault / rel).read_text(encoding="utf-8")


def bytes_hash(vault, rel: str) -> str:
    """The hash a note's raw bytes define, computed independently of Ark."""
    return hashlib.sha256((vault / rel).read_bytes()).hexdigest()


def content_hash(ark_server, rel: str) -> str:
    result = ark_server.call("read", path=rel)
    assert not result.is_error, result.content
    return result.meta["content_hash"]


def test_read_meta_carries_the_sha256_of_the_notes_raw_bytes(ark_server):
    rel = "笔记/方舟计划.md"

    result = ark_server.call("read", path=rel)

    assert result.meta["content_hash"] == bytes_hash(ark_server.vault, rel)
    assert result.content[0].text == read(ark_server.vault, rel)  # the body stays pure Markdown


def test_content_hash_covers_the_whole_file_whichever_range_was_shown(ark_server):
    rel = "笔记/方舟计划.md"

    whole = ark_server.call("read", path=rel)
    part = ark_server.call("read", path=rel, range=[3, 4])

    assert part.meta["shown_range"] == [3, 4]
    assert part.meta["content_hash"] == whole.meta["content_hash"] == bytes_hash(ark_server.vault, rel)


def test_content_hash_changes_when_the_note_changes_on_disk(ark_server):
    rel = "笔记/方舟计划.md"
    before = content_hash(ark_server, rel)

    (ark_server.vault / rel).write_text("# 方舟计划\n\n别处改过。\n", encoding="utf-8", newline="\n")

    assert content_hash(ark_server, rel) == bytes_hash(ark_server.vault, rel)
    assert content_hash(ark_server, rel) != before


# --- writes refuse a stale `expected_hash` ------------------------------------------------


def vault_files(vault) -> dict:
    return {p: p.read_bytes() for p in vault.rglob("*") if p.is_file() and ".git" not in p.parts}


def tool_message(result) -> str:
    """A tool's own failure text, without the SDK's stable `Error executing tool <name>: ` wrapper."""
    text = result.content[0].text
    head, sep, rest = text.partition(": ")
    return rest if sep and head.startswith("Error executing tool ") else text


def assert_conflict_without_trace(ark_server, tool: str, **call):
    """Call `tool` expecting a concurrency refusal that touched neither the vault nor git."""
    files, log = vault_files(ark_server.vault), subjects(ark_server.vault)

    result = ark_server.call(tool, **call)

    assert result.is_error, result.content
    assert tool_message(result).startswith("VAULT_CONTENT_CONFLICT:"), result.content[0].text
    assert vault_files(ark_server.vault) == files
    assert subjects(ark_server.vault) == log
    return result


def test_patch_with_a_stale_expected_hash_is_refused_without_trace(ark_server):
    rel = "笔记/方舟计划.md"
    stale = content_hash(ark_server, rel)
    # Somebody else edited a different part of the note; the text `patch` targets still exists.
    (ark_server.vault / rel).write_text(
        "# 方舟计划\n\n旁处新增的一行。\n\n第一行：目标\n第二行：范围\n第三行：风险\n第四行：里程碑\n",
        encoding="utf-8",
        newline="\n",
    )

    result = assert_conflict_without_trace(
        ark_server, "patch", path=rel, find="第三行：风险", replace="第三行：风险与对策", expected_hash=stale
    )

    assert stale[:8] in result.content[0].text  # the hash the caller held
    assert bytes_hash(ark_server.vault, rel)[:8] in result.content[0].text  # the note's current one


def test_a_stale_hash_wins_over_a_missing_find_so_a_conflict_is_not_mistaken_for_a_typo(ark_server):
    """The line `patch` was going to edit is gone as well: the conflict is the real diagnosis."""
    rel = "笔记/方舟计划.md"
    stale = content_hash(ark_server, rel)
    (ark_server.vault / rel).write_text("# 方舟计划\n\n整篇被人重写过。\n", encoding="utf-8", newline="\n")

    result = assert_conflict_without_trace(
        ark_server, "patch", path=rel, find="第三行：风险", replace="第三行：风险与对策", expected_hash=stale
    )

    assert "not found" not in result.content[0].text
    assert "find" not in tool_message(result)


def test_patch_with_a_matching_expected_hash_edits_as_usual(ark_server):
    rel = "笔记/方舟计划.md"
    fresh = content_hash(ark_server, rel)

    ark_server.text("patch", path=rel, find="第三行：风险", replace="第三行：风险与对策", expected_hash=fresh)

    assert read(ark_server.vault, rel) == (
        "# 方舟计划\n\n第一行：目标\n第二行：范围\n第三行：风险与对策\n第四行：里程碑\n"
    )
    assert subjects(ark_server.vault)[0] == f"ark(unknown): patch {rel}"


def test_patch_without_expected_hash_keeps_working_on_a_note_that_changed(ark_server):
    """Backward compatibility: omitting the hash is the old behaviour, unchanged."""
    rel = "笔记/方舟计划.md"
    (ark_server.vault / rel).write_text(
        "# 方舟计划\n\n旁处新增的一行。\n\n第一行：目标\n第二行：范围\n第三行：风险\n第四行：里程碑\n",
        encoding="utf-8",
        newline="\n",
    )

    ark_server.text("patch", path=rel, find="第三行：风险", replace="第三行：风险与对策")

    assert "第三行：风险与对策" in read(ark_server.vault, rel)
    assert "旁处新增的一行。" in read(ark_server.vault, rel)


# --- `write` ------------------------------------------------------------------------------


def overwrite_elsewhere(vault, rel: str, text: str) -> None:
    """Someone else rewrites the note after the caller read it."""
    (vault / rel).write_text(text, encoding="utf-8", newline="\n")


def test_overwrite_with_a_stale_expected_hash_is_refused_without_trace(ark_server):
    rel = "收件箱.md"
    stale = content_hash(ark_server, rel)
    overwrite_elsewhere(ark_server.vault, rel, "# 收件箱\n\n别处加的内容。\n")

    assert_conflict_without_trace(
        ark_server, "write", path=rel, content="# 收件箱\n\n我的覆盖。\n", mode="overwrite", expected_hash=stale
    )

    assert read(ark_server.vault, rel) == "# 收件箱\n\n别处加的内容。\n"


def test_append_with_a_stale_expected_hash_is_refused_without_trace(ark_server):
    rel = "收件箱.md"
    stale = content_hash(ark_server, rel)
    overwrite_elsewhere(ark_server.vault, rel, "# 收件箱\n\n别处加的内容。\n")

    assert_conflict_without_trace(
        ark_server, "write", path=rel, content="- 我的追加\n", mode="append", expected_hash=stale
    )

    assert read(ark_server.vault, rel) == "# 收件箱\n\n别处加的内容。\n"


def test_append_with_a_matching_expected_hash_appends_as_usual(ark_server):
    rel = "收件箱.md"
    fresh = content_hash(ark_server, rel)

    ark_server.text("write", path=rel, content="- 新条目\n", mode="append", expected_hash=fresh)

    assert read(ark_server.vault, rel) == "# 收件箱\n\n待整理。\n- 新条目\n"
    assert subjects(ark_server.vault)[0] == f"ark(unknown): write {rel}"


def test_create_that_names_an_expected_hash_is_a_parameter_error(ark_server):
    rel = "笔记/新想法.md"
    files, log = vault_files(ark_server.vault), subjects(ark_server.vault)

    result = ark_server.call(
        "write", path=rel, content="# 新想法\n", mode="create", expected_hash=bytes_hash(ark_server.vault, "收件箱.md")
    )

    assert result.is_error
    message = tool_message(result)
    assert not message.startswith("VAULT_CONTENT_CONFLICT:")  # a parameter error, not a conflict
    assert "expected_hash" in message and "create" in message
    assert not (ark_server.vault / rel).exists()
    assert vault_files(ark_server.vault) == files
    assert subjects(ark_server.vault) == log


def test_write_without_expected_hash_keeps_working_on_a_note_that_changed(ark_server):
    rel = "收件箱.md"
    overwrite_elsewhere(ark_server.vault, rel, "# 收件箱\n\n别处加的内容。\n")

    ark_server.text("write", path=rel, content="- 追加\n", mode="append")

    assert read(ark_server.vault, rel) == "# 收件箱\n\n别处加的内容。\n- 追加\n"


# --- `set_props` --------------------------------------------------------------------------


def test_set_props_with_a_stale_expected_hash_is_refused_without_trace(ark_server):
    rel = "收件箱.md"
    stale = content_hash(ark_server, rel)
    overwrite_elsewhere(ark_server.vault, rel, "# 收件箱\n\n别处加的内容。\n")

    assert_conflict_without_trace(ark_server, "set_props", path=rel, props={"status": "done"}, expected_hash=stale)

    assert read(ark_server.vault, rel) == "# 收件箱\n\n别处加的内容。\n"


def test_set_props_with_a_matching_expected_hash_sets_the_property(ark_server):
    rel = "收件箱.md"
    fresh = content_hash(ark_server, rel)

    ark_server.text("set_props", path=rel, props={"status": "done"}, expected_hash=fresh)

    assert read(ark_server.vault, rel) == '---\nstatus: done\n---\n# 收件箱\n\n待整理。\n'
    assert subjects(ark_server.vault)[0] == f"ark(unknown): set_props {rel}"


def test_set_props_without_expected_hash_keeps_working_on_a_note_that_changed(ark_server):
    rel = "收件箱.md"
    overwrite_elsewhere(ark_server.vault, rel, "# 收件箱\n\n别处加的内容。\n")

    ark_server.text("set_props", path=rel, props={"status": "done"})

    assert read(ark_server.vault, rel) == '---\nstatus: done\n---\n# 收件箱\n\n别处加的内容。\n'


# --- two writers holding the same hash ----------------------------------------------------


def test_two_writers_with_one_shared_hash_leave_exactly_one_edit(ark_server):
    """Both callers read the same version; the lock decides, and the loser is refused.

    The check and the write are one critical section, so one of the two must find the note
    changed by the other. Without that, both compare equal and the second silently overwrites
    the first - the exact lost-update the ticket forbids.
    """
    from concurrent.futures import ThreadPoolExecutor

    rel = "笔记/方舟计划.md"
    shared = content_hash(ark_server, rel)
    log_before = subjects(ark_server.vault)
    original = read(ark_server.vault, rel)

    def edit(i: int):
        return ark_server.call(
            "patch", path=rel, find="第三行：风险", replace=f"第三行：风险-{i}", expected_hash=shared
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(edit, range(2)))

    errors = [r for r in results if r.is_error]
    assert len(errors) == 1, [r.content for r in results]
    assert tool_message(errors[0]).startswith("VAULT_CONTENT_CONFLICT:")
    # The note holds the winner's edit and nothing else: no second write landed on top of it.
    winner = next(i for i, r in enumerate(results) if not r.is_error)
    assert read(ark_server.vault, rel) == original.replace("第三行：风险", f"第三行：风险-{winner}")
    assert len(subjects(ark_server.vault)) == len(log_before) + 1  # one edit, one commit
