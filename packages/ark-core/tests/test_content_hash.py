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
