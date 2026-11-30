"""`links`, observed through the tool result."""

import hashlib
import json
import subprocess


def add_notes(vault, notes: dict[str, str]) -> None:
    """Write notes into the vault and commit them, so later tests start from a clean tree."""
    for rel, text in notes.items():
        path = vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    for args in (["add", "--", *notes], ["commit", "-q", "-m", "add link notes"]):
        subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
            cwd=vault,
            check=True,
            capture_output=True,
        )


def git(vault, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def git_log(vault) -> list[str]:
    """Commit subjects, newest first."""
    return git(vault, "log", "--format=%s").splitlines()


def links(ark_server, path: str) -> dict:
    return json.loads(ark_server.text("links", path=path))


def test_wikilinks_give_outgoing_links_and_backlinks(ark_server):
    add_notes(
        ark_server.vault,
        {
            "笔记/索引.md": "# 索引\n\n见 [[方舟计划]] 和 [[三体]]。\n",
            "收件箱.md": "# 收件箱\n\n先看 [[方舟计划]]。\n",
        },
    )

    plan = links(ark_server, "笔记/方舟计划.md")
    index = links(ark_server, "笔记/索引.md")

    assert plan["outgoing"] == []
    assert plan["backlinks"] == ["收件箱.md", "笔记/索引.md"]
    assert index["outgoing"] == ["笔记/方舟计划.md", "笔记/读书/三体.md"]
    assert index["backlinks"] == []


def test_markdown_links_resolve_relative_to_the_linking_note(ark_server):
    add_notes(
        ark_server.vault,
        {
            "笔记/读书/书单.md": "[三体](三体.md) 和 [计划](../方舟计划.md#风险) 和 [收件箱](/收件箱.md)\n",
        },
    )

    shelf = links(ark_server, "笔记/读书/书单.md")

    assert shelf["outgoing"] == ["收件箱.md", "笔记/方舟计划.md", "笔记/读书/三体.md"]
    assert links(ark_server, "笔记/读书/三体.md")["backlinks"] == ["笔记/读书/书单.md"]


def test_percent_encoded_and_extensionless_markdown_links_resolve(ark_server):
    add_notes(
        ark_server.vault,
        {
            "笔记/读书/我的 书单.md": "[a](%E4%B8%89%E4%BD%93.md) [b](<../方舟计划>) [c](./三体)\n",
        },
    )

    assert links(ark_server, "笔记/读书/我的 书单.md")["outgoing"] == ["笔记/方舟计划.md", "笔记/读书/三体.md"]


def test_alias_heading_embed_and_path_forms_of_wikilinks(ark_server):
    add_notes(
        ark_server.vault,
        {
            "收件箱.md": "[[方舟计划|计划]] [[三体#第一章]] ![[读书/三体]] [[笔记/方舟计划.md]]\n",
        },
    )

    assert links(ark_server, "收件箱.md")["outgoing"] == ["笔记/方舟计划.md", "笔记/读书/三体.md"]


def test_code_external_and_unresolved_links_are_not_links(ark_server):
    add_notes(
        ark_server.vault,
        {
            "收件箱.md": (
                "`[[方舟计划]]`\n\n```\n[[三体]]\n[x](笔记/方舟计划.md)\n```\n\n"
                "[web](https://example.com/a.md) [[不存在]] [x](不存在.md) [up](../../x.md)\n"
            ),
        },
    )

    assert links(ark_server, "收件箱.md")["outgoing"] == []


def test_links_rejects_missing_and_out_of_vault_notes(ark_server):
    for path in ("不存在.md", "../x.md"):
        assert ark_server.call("links", path=path).is_error


def read(vault, rel: str) -> str:
    return (vault / rel).read_bytes().decode("utf-8")


def test_move_renames_the_note_and_updates_inbound_wikilinks_in_one_commit(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"收件箱.md": "先看 [[方舟计划]]。\n", "笔记/索引.md": "见 [[方舟计划#风险|计划]]\n"})
    before = git_log(vault)

    ark_server.text("move", src="笔记/方舟计划.md", dst="笔记/项目/方舟路线.md")

    assert not (vault / "笔记/方舟计划.md").exists()
    assert (vault / "笔记/项目/方舟路线.md").exists()
    assert read(vault, "收件箱.md") == "先看 [[方舟路线]]。\n"
    assert read(vault, "笔记/索引.md") == "见 [[方舟路线#风险|计划]]\n"
    after = git_log(vault)
    assert after[1:] == before
    assert after[0] == "ark(unknown): move 笔记/方舟计划.md -> 笔记/项目/方舟路线.md"
    changed = git(vault, "-c", "core.quotepath=false", "show", "--no-renames", "--name-only", "--format=", "HEAD").splitlines()
    assert sorted(changed) == sorted(["笔记/方舟计划.md", "笔记/项目/方舟路线.md", "收件箱.md", "笔记/索引.md"])


def test_move_keeps_each_wikilink_style(ark_server):
    vault = ark_server.vault
    add_notes(
        vault,
        {
            "收件箱.md": "[[笔记/方舟计划]] [[方舟计划.md]] ![[方舟计划]] [[ 方舟计划 |计划]] [[方舟计划\\|表内]]\n",
            "笔记/读书/书架.md": "[[读书/三体]] [[三体]] [[笔记/读书/三体#黑暗森林]]\n",
        },
    )

    ark_server.text("move", src="笔记/方舟计划.md", dst="笔记/项目/方舟路线.md")
    ark_server.text("move", src="笔记/读书/三体.md", dst="笔记/文学/三体.md")

    assert read(vault, "收件箱.md") == "[[笔记/项目/方舟路线]] [[方舟路线.md]] ![[方舟路线]] [[ 方舟路线 |计划]] [[方舟路线\\|表内]]\n"
    assert read(vault, "笔记/读书/书架.md") == "[[文学/三体]] [[三体]] [[笔记/文学/三体#黑暗森林]]\n"


def test_a_short_wikilink_gets_a_folder_when_the_move_makes_it_ambiguous(ark_server):
    vault = ark_server.vault
    add_notes(
        vault,
        {
            "笔记/a/x.md": "x in a\n",
            "笔记/b/x.md": "x in b\n",
            "笔记/a/n.md": "[[x]]\n",
        },
    )
    assert links(ark_server, "笔记/a/n.md")["outgoing"] == ["笔记/a/x.md"]

    ark_server.text("move", src="笔记/a/x.md", dst="笔记/d/x.md")

    assert read(vault, "笔记/a/n.md") == "[[d/x]]\n"
    assert links(ark_server, "笔记/a/n.md")["outgoing"] == ["笔记/d/x.md"]


def test_move_keeps_each_markdown_link_style(ark_server):
    vault = ark_server.vault
    add_notes(
        vault,
        {
            "笔记/读书/书单.md": (
                "[a](../方舟计划.md#风险) [b](/笔记/方舟计划.md) [c](../方舟计划) "
                "[d](<../方舟计划.md> \"计划\") [e](../%E6%96%B9%E8%88%9F%E8%AE%A1%E5%88%92.md) ![f](../方舟计划.md)\n"
            ),
            "笔记/周报.md": "[g](./方舟计划.md) [h](方舟计划.md?x=1)\n",
        },
    )

    ark_server.text("move", src="笔记/方舟计划.md", dst="归档/方舟路线.md")

    assert read(vault, "笔记/读书/书单.md") == (
        "[a](../../归档/方舟路线.md#风险) [b](/归档/方舟路线.md) [c](../../归档/方舟路线) "
        "[d](<../../归档/方舟路线.md> \"计划\") [e](../../%E5%BD%92%E6%A1%A3/%E6%96%B9%E8%88%9F%E8%B7%AF%E7%BA%BF.md) ![f](../../归档/方舟路线.md)\n"
    )
    assert read(vault, "笔记/周报.md") == "[g](../归档/方舟路线.md) [h](../归档/方舟路线.md?x=1)\n"


def test_moved_note_keeps_its_own_links_working(ark_server):
    vault = ark_server.vault
    add_notes(
        vault,
        {
            "笔记/读书/书单.md": "[三体](三体.md) [[方舟计划]] [[书单]] [self](书单.md)\n",
        },
    )

    ark_server.text("move", src="笔记/读书/书单.md", dst="归档/书单.md")

    assert read(vault, "归档/书单.md") == "[三体](../笔记/读书/三体.md) [[方舟计划]] [[书单]] [self](书单.md)\n"
    assert sorted(links(ark_server, "归档/书单.md")["outgoing"]) == ["归档/书单.md", "笔记/方舟计划.md", "笔记/读书/三体.md"]


def test_move_undo_with_git_revert_restores_links_and_location(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"收件箱.md": "[[方舟计划]] [x](笔记/方舟计划.md)\n"})
    def snapshot():  # git revert may check files out with CRLF on Windows
        return {
            p.relative_to(vault): p.read_bytes().replace(b"\r\n", b"\n")
            for p in vault.rglob("*")
            if p.is_file() and ".git" not in p.parts and ".ark" not in p.parts
        }

    files = snapshot()
    ark_server.text("move", src="笔记/方舟计划.md", dst="归档/方舟路线.md")

    git(vault, "-c", "user.name=t", "-c", "user.email=t@e", "revert", "--no-edit", "HEAD")

    assert snapshot() == files


def test_move_onto_an_existing_note_is_a_tool_error_and_changes_nothing(ark_server):
    assert_move_refused(ark_server, src="笔记/方舟计划.md", dst="收件箱.md")


def test_move_of_a_missing_note_is_a_tool_error(ark_server):
    assert_move_refused(ark_server, src="不存在.md", dst="新.md")


def test_move_in_or_out_of_readonly_or_outside_the_vault_is_refused(ark_server):
    assert_move_refused(ark_server, src="raw/原文.md", dst="原文.md")
    assert_move_refused(ark_server, src="收件箱.md", dst="raw/收件箱.md")
    assert_move_refused(ark_server, src="笔记/../raw/原文.md", dst="x.md")
    assert_move_refused(ark_server, src="../外面.md", dst="x.md")
    assert_move_refused(ark_server, src="收件箱.md", dst="../外面.md")
    assert_move_refused(ark_server, src=str(ark_server.vault / "收件箱.md"), dst="x.md")
    assert not (ark_server.vault.parent / "外面.md").exists()


def test_move_records_the_host(ark_server):
    ark_server.text("move", src="收件箱.md", dst="归档/收件箱.md", host="claude-code")

    assert git_log(ark_server.vault)[0] == "ark(claude-code): move 收件箱.md -> 归档/收件箱.md"


def test_manual_edits_in_touched_notes_are_snapshotted_but_other_notes_stay_dirty(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"收件箱.md": "[[方舟计划]]\n"})
    (vault / "收件箱.md").write_text("[[方舟计划]] 手改\n", encoding="utf-8", newline="\n")
    (vault / "笔记/读书/三体.md").write_text("手改的无关笔记\n", encoding="utf-8", newline="\n")

    ark_server.text("move", src="笔记/方舟计划.md", dst="归档/方舟路线.md")

    log = git_log(vault)
    assert log[0].startswith("ark(unknown): move ")
    assert log[1].startswith("ark(unknown): snapshot ") and "收件箱.md" in log[1]
    assert git(vault, "show", "HEAD~1:收件箱.md") == "[[方舟计划]] 手改"
    assert read(vault, "收件箱.md") == "[[方舟路线]] 手改\n"
    assert git(vault, "-c", "core.quotepath=false", "status", "--porcelain", "--untracked-files=no") == "M 笔记/读书/三体.md"
    assert read(vault, "笔记/读书/三体.md") == "手改的无关笔记\n"


def test_links_in_readonly_notes_are_left_alone(ark_server):
    vault = ark_server.vault
    (vault / "raw/引用.md").write_text("[x](../收件箱.md)\n", encoding="utf-8", newline="\n")
    git(vault, "add", "--", "raw/引用.md")
    git(vault, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "-m", "raw ref")

    result = ark_server.text("move", src="收件箱.md", dst="归档/收件箱.md")

    assert read(vault, "raw/引用.md") == "[x](../收件箱.md)\n"
    assert "raw/引用.md" in result


def assert_move_refused(ark_server, **call):
    vault = ark_server.vault
    files = {p: p.read_bytes() for p in vault.rglob("*") if p.is_file() and ".git" not in p.parts}
    log = git_log(vault)

    result = ark_server.call("move", **call)

    assert result.is_error
    assert {p: p.read_bytes() for p in vault.rglob("*") if p.is_file() and ".git" not in p.parts} == files
    assert git_log(vault) == log


def test_move_only_handles_markdown_notes(ark_server):
    assert_move_refused(ark_server, src="收件箱.md", dst="收件箱.txt")


# ------------------------------------------------------- annotations ride along (ticket 03)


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


def test_move_carries_the_notes_annotations_to_the_new_path(ark_server):
    from ark_core import annotations

    vault = ark_server.vault
    created = _annotate(vault, "笔记/方舟计划.md", "第三行：风险", None, 4)

    ark_server.text("move", src="笔记/方舟计划.md", dst="归档/方舟路线.md")

    # The review record is where the note is, and it names the new path.
    assert not (vault / annotations.annotation_rel("笔记/方舟计划.md")).exists()
    moved = annotations.load(vault, "归档/方舟路线.md")
    assert moved["note_path"] == "归档/方舟路线.md"
    assert [a["id"] for a in moved["annotations"]] == [created["id"]]
    # Reading the old path answers "nothing", not a stale copy.
    assert annotations.load(vault, "笔记/方舟计划.md")["annotations"] == []


def test_move_puts_the_note_and_its_annotations_in_one_undoable_commit(ark_server):
    """One `git revert HEAD` must restore the note's location *and* its annotations together.

    This is the whole reason the annotation file joins `move`'s file set instead of committing
    itself: a second operation commit would let an undo restore the note while leaving the
    annotations orphaned under the old hash — exactly the state this feature exists to prevent.
    The annotation file here is uncommitted (a human UI write, ADR 0005), so `history` also
    saves it as a pre-write user snapshot; that is not an Ark operation and `undo` skips it.
    """
    from ark_core import annotations

    vault = ark_server.vault
    add_notes(vault, {"收件箱.md": "[[方舟计划]] [x](笔记/方舟计划.md)\n"})
    _annotate(vault, "笔记/方舟计划.md", "第三行：风险", None, 4)

    def snapshot():  # git revert may check files out with CRLF on Windows
        return {
            p.relative_to(vault): p.read_bytes().replace(b"\r\n", b"\n")
            for p in vault.rglob("*")
            if p.is_file() and ".git" not in p.parts and ".ark" not in p.parts
        }

    def operations() -> list[str]:
        """The undoable commits: every Ark subject except the pre-write user snapshots."""
        return [s for s in git_log(vault) if s.startswith("ark(") and ": snapshot " not in s]

    before = snapshot()
    operations_before = operations()

    ark_server.text("move", src="笔记/方舟计划.md", dst="归档/方舟路线.md")

    # Exactly one undoable operation, and both annotation paths ride in it (as a rename pair:
    # git's rename detection folds `old → new`, so `--no-renames` is what lists both ends).
    assert len(operations()) == len(operations_before) + 1
    touched = git(
        vault, "show", "--no-renames", "--name-only", "--format=", "-z", "HEAD"
    ).split("\0")
    assert annotations.annotation_rel("归档/方舟路线.md") in touched
    assert annotations.annotation_rel("笔记/方舟计划.md") in touched

    git(vault, "-c", "user.name=t", "-c", "user.email=t@e", "revert", "--no-edit", "HEAD")

    assert snapshot() == before
    restored = annotations.load(vault, "笔记/方舟计划.md")
    assert [a["comment"] for a in restored["annotations"]] == ["这句要删。"]
    assert annotations.load(vault, "归档/方舟路线.md")["annotations"] == []


def test_move_of_a_note_without_annotations_still_commits_only_the_note(ark_server):
    """No annotation file means no extra path in the commit — the common case stays as it was."""
    vault = ark_server.vault

    ark_server.text("move", src="笔记/方舟计划.md", dst="归档/方舟路线.md")

    touched = git(vault, "show", "--name-only", "--format=", "-z", "HEAD").split("\0")
    assert not [rel for rel in touched if "annotations" in rel]


def test_move_refuses_when_the_destination_already_has_annotations(ark_server):
    """Two notes' review records never merge: the move is refused and nothing changes."""
    from ark_core import annotations

    vault = ark_server.vault
    _annotate(vault, "笔记/方舟计划.md", "第三行：风险", None, 4)
    # A stale record for the destination: the note is gone, its annotations were never cleaned.
    annotations.create(
        vault, "归档/方舟路线.md", scope="page", tag="idea", anchor=None, comment="旧的想法。"
    )

    result = ark_server.call("move", src="笔记/方舟计划.md", dst="归档/方舟路线.md")

    assert result.is_error
    assert "annotations" in result.content[0].text
    assert (vault / "笔记/方舟计划.md").is_file()
    assert annotations.load(vault, "笔记/方舟计划.md")["annotations"]
    assert len(annotations.load(vault, "归档/方舟路线.md")["annotations"]) == 1

