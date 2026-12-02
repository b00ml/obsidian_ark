"""`delete`, observed through tool results, vault files, `git log` and `undo`.

Every deletion, every backlink rewrite and every annotation file removal rides one commit, so one
`undo` restores every byte. Nothing here imports the tool's own helpers: the facts are the files,
the history and what the tool answered.
"""

import hashlib
import subprocess


def git(vault, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def git_log(vault) -> list[str]:
    """Commit subjects, newest first."""
    return git(vault, "log", "--format=%s").splitlines()


def commits(vault) -> list[str]:
    """The undoable commits: every Ark subject except the pre-write user snapshots."""
    return [s for s in git_log(vault) if s.startswith("ark(") and ": snapshot " not in s]


def touched(vault) -> list[str]:
    """The vault-relative paths the newest commit changed, deletions included."""
    out = git(vault, "show", "--no-renames", "--name-only", "--format=", "-z", "HEAD")
    return [rel for rel in out.split("\0") if rel]


def add_notes(vault, notes: dict[str, str]) -> None:
    """Write notes into the vault and commit them, so later checks start from a clean tree."""
    for rel, text in notes.items():
        path = vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    for args in (["add", "--", *notes], ["commit", "-q", "-m", "add delete notes"]):
        subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
            cwd=vault,
            check=True,
            capture_output=True,
        )


def read(vault, rel: str) -> str:
    """The note's text; `git revert` may check files out with CRLF on Windows."""
    return (vault / rel).read_bytes().decode("utf-8").replace("\r\n", "\n")


def snapshot(vault) -> dict:
    """Every file and its bytes; `git revert` may check files out with CRLF on Windows."""
    return {
        p.relative_to(vault): p.read_bytes().replace(b"\r\n", b"\n")
        for p in vault.rglob("*")
        if p.is_file() and ".git" not in p.parts and ".ark" not in p.parts
    }


def test_delete_removes_a_note_in_one_commit(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"笔记/临时.md": "# 临时\n\n已被吸收。\n"})
    before = git_log(vault)

    result = ark_server.text("delete", paths=[{"path": "笔记/临时.md"}], host="claude-code")

    assert not (vault / "笔记/临时.md").exists()
    assert git_log(vault)[1:] == before
    assert git_log(vault)[0] == "ark(claude-code): delete 笔记/临时.md"
    assert "笔记/临时.md" in result


def test_deleting_several_notes_is_still_one_commit(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"笔记/一份.md": "# 一\n", "笔记/二份.md": "# 二\n"})
    operations_before = commits(vault)

    ark_server.text("delete", paths=[{"path": "笔记/一份.md"}, {"path": "笔记/二份.md"}])

    assert not (vault / "笔记/一份.md").exists()
    assert not (vault / "笔记/二份.md").exists()
    assert len(commits(vault)) == len(operations_before) + 1
    assert sorted(touched(vault)) == ["笔记/一份.md", "笔记/二份.md"]
    # Both names are in the one subject, so the history says what the commit removed.
    assert git_log(vault)[0].startswith("ark(unknown): delete 2 notes: ")
    assert "笔记/一份.md" in git_log(vault)[0] and "笔记/二份.md" in git_log(vault)[0]


def test_one_undo_restores_every_deleted_byte(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"笔记/一份.md": "# 一\n\n正文。\n", "笔记/二份.md": "# 二\n\n没有尾换行"})
    freed = snapshot(vault)

    ark_server.text("delete", paths=[{"path": "笔记/一份.md"}, {"path": "笔记/二份.md"}])
    deleted = git(vault, "rev-parse", "HEAD")

    ark_server.text("undo", commit=deleted[:8])

    assert snapshot(vault) == freed
    assert read(vault, "笔记/二份.md") == "# 二\n\n没有尾换行"


# --------------------------------------------------- a replacement note absorbs the links


def test_a_replacement_re_points_wikilinks_and_markdown_links_in_the_same_commit(ark_server):
    vault = ark_server.vault
    add_notes(
        vault,
        {
            "收件箱.md": "见 [[碎片]] 与 [[碎片#要点|原计划]]；另见 [碎片](笔记/碎片.md)。\n",
            "笔记/索引.md": "[[笔记/碎片]]\n",
            "笔记/碎片.md": "# 碎片\n\n被吸收。\n",
            "笔记/成熟.md": "# 成熟\n\n已吸收。\n",
        },
    )
    operations_before = commits(vault)

    ark_server.text(
        "delete",
        paths=[{"path": "笔记/碎片.md", "replacement": "笔记/成熟.md"}],
        host="claude-code",
    )

    assert not (vault / "笔记/碎片.md").exists()
    # A wikilink's display text becomes the new target's name, as `move` writes it; a markdown
    # label is the author's own text, so only its url changes — `move` keeps labels too.
    assert read(vault, "收件箱.md") == "见 [[成熟]] 与 [[成熟#要点|原计划]]；另见 [碎片](笔记/成熟.md)。\n"
    assert read(vault, "笔记/索引.md") == "[[笔记/成熟]]\n"
    # The rewrite and the deletion are one operation, so history gains exactly one commit.
    assert len(commits(vault)) == len(operations_before) + 1
    assert sorted(touched(vault)) == sorted(["收件箱.md", "笔记/索引.md", "笔记/碎片.md"]), touched(vault)
    assert git_log(vault)[0].startswith("ark(claude-code): delete 笔记/碎片.md")


def test_delete_and_move_rewrite_the_same_link_samples_the_same_way(ark_server):
    """`delete` re-points links with `move`'s rules, so the same samples must come out identical.

    The samples are the forms both tools have to understand: display text on a wikilink, a
    `#小标题` fragment, a wiki and a markdown pseudo-link inside a fenced block, plain markdown
    links in both url styles, and a percent-encoded url. The same notes are laid down twice, once
    per leg, so both tools start from identical bytes without an `undo` in between: `git revert`
    checks a file out with CRLF on Windows, and the tokenizer's fence rule does not close on `\\r`,
    so a reverted sample would be read differently from the original.
    """
    samples = (
        "[[碎片]] [[碎片|别名]] [[碎片#小标题]] ![[碎片]] [[笔记/碎片.md]]\n"
        "\n```\n[[碎片]]\n[碎片](碎片.md)\n```\n"
        "\n[frag](碎片.md#小标题) [abs](/笔记/碎片.md) [enc](%E7%A2%8E%E7%89%87.md)\n"
    )

    def lay_down(vault, *, replacement: bool) -> None:
        """The sample vault as each tool needs to see it: the target note and, for `delete`, its
        replacement (which `move` must not find in place, since it refuses an existing destination)."""
        notes = {"笔记/读者.md": samples, "笔记/碎片.md": "# 碎片\n\n被吸收。\n"}
        if replacement:
            notes["归档/成熟.md"] = "# 成熟\n"
        add_notes(vault, notes)

    vault = ark_server.vault
    lay_down(vault, replacement=True)
    ark_server.text("delete", paths=[{"path": "笔记/碎片.md", "replacement": "归档/成熟.md"}])
    by_delete = read(vault, "笔记/读者.md")

    lay_down(vault, replacement=False)  # the same samples again, for the second leg
    # The first leg left the replacement note behind; it has no inbound link now, so dropping it
    # is a no-op for the samples and gives `move` the free destination it requires.
    ark_server.text("delete", paths=[{"path": "归档/成熟.md"}])
    ark_server.text("move", src="笔记/碎片.md", dst="归档/成熟.md")
    by_move = read(vault, "笔记/读者.md")

    assert by_move == by_delete
    # And the samples really were rewritten: one that resolved to nothing would pass vacuously.
    assert "[[成熟]] [[成熟|别名]] [[成熟#小标题]] ![[成熟]] [[归档/成熟.md]]" in by_move
    assert "[frag](../归档/成熟.md#小标题) [abs](/归档/成熟.md) [enc](../%E5%BD%92%E6%A1%A3/%E6%88%90%E7%86%9F.md)" in by_move
    assert "```\n[[碎片]]\n[碎片](碎片.md)\n```" in by_move  # code fences are never links


def test_a_link_written_by_the_replacement_itself_is_re_pointed_too(ark_server):
    """*Every* link to the deleted note is re-pointed, including the one the absorbing note holds.

    The spec is unconditional, so the replacement's own back-reference becomes a reference to
    itself; the alternative — leaving it — would leave a link pointing at a path that no longer
    exists, which is exactly what a replacement is given to prevent.
    """
    vault = ark_server.vault
    add_notes(
        vault,
        {
            "笔记/成熟.md": "# 成熟\n\n延续自 [[碎片]]，也见 [旧](碎片.md)。\n",
            "笔记/碎片.md": "# 碎片\n",
        },
    )

    ark_server.text("delete", paths=[{"path": "笔记/碎片.md", "replacement": "笔记/成熟.md"}])

    assert read(vault, "笔记/成熟.md") == "# 成熟\n\n延续自 [[成熟]]，也见 [旧](成熟.md)。\n"


# --------------------------------------------------------------- no replacement: links stay


def test_without_a_replacement_inbound_links_are_untouched_and_the_result_lists_them(ark_server):
    vault = ark_server.vault
    add_notes(
        vault,
        {
            "收件箱.md": "见 [[碎片]] 与 [碎片](笔记/碎片.md)。\n",
            "笔记/索引.md": "[[碎片|计划]]\n",
            "笔记/安静.md": "这里谁都不指向。\n",
            "笔记/碎片.md": "# 碎片\n",
        },
    )

    result = ark_server.text("delete", paths=[{"path": "笔记/碎片.md"}])

    assert not (vault / "笔记/碎片.md").exists()
    # Without a replacement nothing is rewritten: the caller decides what to do with the links.
    assert read(vault, "收件箱.md") == "见 [[碎片]] 与 [碎片](笔记/碎片.md)。\n"
    assert read(vault, "笔记/索引.md") == "[[碎片|计划]]\n"
    # And the answer says which notes still point at what was deleted.
    assert "收件箱.md" in result
    assert "笔记/索引.md" in result
    assert "笔记/安静.md" not in result


def test_a_note_with_no_backlinks_is_deleted_without_a_dangling_report(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"笔记/孤岛.md": "# 孤岛\n"})

    result = ark_server.text("delete", paths=[{"path": "笔记/孤岛.md"}])

    assert not (vault / "笔记/孤岛.md").exists()
    assert "笔记/孤岛.md" in result
    assert "still linked from" not in result


def test_a_readonly_note_keeps_its_link_and_is_named_in_the_result(ark_server):
    """A readonly note is never written, so its link stays and the answer has to say so."""
    vault = ark_server.vault
    (vault / "raw/引用.md").write_text("[[碎片]]\n", encoding="utf-8", newline="\n")
    git(vault, "add", "--", "raw/引用.md")
    git(vault, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "-m", "raw ref")
    add_notes(vault, {"笔记/碎片.md": "# 碎片\n", "笔记/成熟.md": "# 成熟\n"})

    result = ark_server.text("delete", paths=[{"path": "笔记/碎片.md", "replacement": "笔记/成熟.md"}])

    assert read(vault, "raw/引用.md") == "[[碎片]]\n"  # exactly as written: read-only
    assert "raw/引用.md" in result


# ---------------------------------------------------------------- whole-call refusals


def assert_delete_refused(ark_server, paths) -> str:
    """Call `delete` and prove nothing moved: no file changed, no new commit."""
    vault = ark_server.vault
    files = {p: p.read_bytes() for p in vault.rglob("*") if p.is_file() and ".git" not in p.parts and ".ark" not in p.parts}
    log = git_log(vault)

    result = ark_server.call("delete", paths=paths)

    assert result.is_error
    assert {
        p: p.read_bytes() for p in vault.rglob("*") if p.is_file() and ".git" not in p.parts and ".ark" not in p.parts
    } == files
    assert git_log(vault) == log
    return result.content[0].text


def test_one_readonly_path_refuses_the_whole_call_and_changes_nothing(ark_server):
    text = assert_delete_refused(
        ark_server, [{"path": "收件箱.md"}, {"path": "raw/原文.md"}]
    )

    assert "read-only" in text


def test_delete_of_a_missing_note_is_a_tool_error_and_makes_no_commit(ark_server):
    text = assert_delete_refused(ark_server, [{"path": "不存在.md"}])

    assert "note not found" in text


def test_delete_outside_the_vault_through_a_dotdot_path_is_refused(ark_server):
    assert_delete_refused(ark_server, [{"path": "笔记/../raw/原文.md"}])
    assert_delete_refused(ark_server, [{"path": "../外面.md"}])


def test_delete_refuses_a_non_markdown_file_and_an_empty_list(ark_server):
    assert_delete_refused(ark_server, [{"path": "笔记/备忘.txt"}])
    assert_delete_refused(ark_server, [])


def test_delete_refuses_a_replacement_that_is_itself_being_deleted(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"笔记/一.md": "# 一\n", "笔记/二.md": "# 二\n"})

    text = assert_delete_refused(
        ark_server, [{"path": "笔记/一.md", "replacement": "笔记/二.md"}, {"path": "笔记/二.md"}]
    )

    assert "replacement" in text


def test_delete_refuses_a_missing_replacement(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"笔记/一.md": "# 一\n"})

    text = assert_delete_refused(ark_server, [{"path": "笔记/一.md", "replacement": "不存在.md"}])

    assert "replacement note not found" in text


def test_delete_of_the_same_note_twice_is_refused(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"笔记/一.md": "# 一\n"})

    text = assert_delete_refused(ark_server, [{"path": "笔记/一.md"}, {"path": "笔记/一.md"}])

    assert "twice" in text


# ------------------------------------------------------- annotations go with the note


def _annotate(vault, note_path: str, exact: str, heading: str | None, line: int) -> dict:
    """One review remark on `note_path`, anchored the way the editor captures it."""
    from ark_core import annotations

    text = (vault / note_path).read_text(encoding="utf-8")
    before, _, after = text.partition(exact)
    return annotations.create(
        vault,
        note_path,
        scope="selection",
        tag="delete",
        anchor={
            "exact": exact,
            "prefix": before[-32:],
            "suffix": after[:32],
            "heading": heading,
            "line_hint": [line, line],
            "base_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        },
        comment="这句要删。",
    )


def test_the_annotation_file_is_deleted_with_its_note_and_restored_by_one_undo(ark_server):
    """The whole reason the annotation path joins the file set: one undo restores both together."""
    from ark_core import annotations

    vault = ark_server.vault
    add_notes(vault, {"收件箱.md": "[[方舟计划]]\n"})
    _annotate(vault, "笔记/方舟计划.md", "第三行：风险", None, 4)
    record = annotations.annotation_rel("笔记/方舟计划.md")
    before = snapshot(vault)
    operations_before = commits(vault)

    ark_server.text("delete", paths=[{"path": "笔记/方舟计划.md"}])

    assert not (vault / "笔记/方舟计划.md").exists()
    assert not (vault / record).exists()
    # Exactly one undoable operation, and the review record rides in it.
    assert len(commits(vault)) == len(operations_before) + 1
    assert record in touched(vault)

    ark_server.text("undo", commit=git(vault, "rev-parse", "HEAD")[:8])

    assert snapshot(vault) == before
    restored = annotations.load(vault, "笔记/方舟计划.md")
    assert [a["comment"] for a in restored["annotations"]] == ["这句要删。"]


def test_delete_of_a_note_without_annotations_names_no_annotation_file(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"笔记/干净.md": "# 干净\n"})

    result = ark_server.text("delete", paths=[{"path": "笔记/干净.md"}])

    assert not [rel for rel in touched(vault) if "annotations" in rel]
    assert "annotations" not in result


# ------------------------------------------- the derived index forgets and remembers


def test_search_and_query_notes_stop_listing_a_deleted_note_and_list_it_after_undo(ark_server):
    vault = ark_server.vault

    def found_paths() -> set[str]:
        hits = ark_server.call("search", query="黑暗森林").structured_content["result"]
        rows = ark_server.call("query_notes", limit=200).structured_content["result"]
        return {hit["path"] for hit in hits} | {row["path"] for row in rows}

    assert "笔记/读书/三体.md" in found_paths()  # warm before the deletion

    ark_server.text("delete", paths=[{"path": "笔记/读书/三体.md"}])

    assert "笔记/读书/三体.md" not in found_paths()

    ark_server.text("undo", commit=git(vault, "rev-parse", "HEAD")[:8])

    assert "笔记/读书/三体.md" in found_paths()
