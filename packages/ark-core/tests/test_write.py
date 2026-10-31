"""`write`, observed through the tool result, vault files and `git log`."""

import subprocess


def git(vault, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def subjects(vault) -> list[str]:
    """Commit subjects, newest first."""
    return git(vault, "log", "--format=%s").splitlines()


def test_create_writes_the_note_and_commits_it(ark_server):
    before = len(subjects(ark_server.vault))

    ark_server.text("write", path="笔记/新想法.md", content="# 新想法\n", mode="create")

    assert (ark_server.vault / "笔记/新想法.md").read_text(encoding="utf-8") == "# 新想法\n"
    assert subjects(ark_server.vault)[0] == "ark(unknown): write 笔记/新想法.md"
    assert len(subjects(ark_server.vault)) == before + 1


def test_host_is_recorded_in_the_commit_message(ark_server):
    ark_server.text("write", path="笔记/新想法.md", content="x", mode="create", host="claude-code")

    assert subjects(ark_server.vault)[0] == "ark(claude-code): write 笔记/新想法.md"


def test_create_on_an_existing_note_is_a_tool_error_and_changes_nothing(ark_server):
    before = subjects(ark_server.vault)

    result = ark_server.call("write", path="收件箱.md", content="覆盖", mode="create")

    assert result.is_error
    assert "收件箱.md" in result.content[0].text
    assert (ark_server.vault / "收件箱.md").read_text(encoding="utf-8") == "# 收件箱\n\n待整理。\n"
    assert subjects(ark_server.vault) == before


def test_overwrite_replaces_the_note_and_commits(ark_server):
    ark_server.text("write", path="收件箱.md", content="# 收件箱\n\n已清空。\n", mode="overwrite")

    assert (ark_server.vault / "收件箱.md").read_text(encoding="utf-8") == "# 收件箱\n\n已清空。\n"
    assert subjects(ark_server.vault)[0] == "ark(unknown): write 收件箱.md"


def test_append_adds_to_the_end_and_commits(ark_server):
    ark_server.text("write", path="收件箱.md", content="- 新条目\n", mode="append")

    assert (ark_server.vault / "收件箱.md").read_text(encoding="utf-8") == "# 收件箱\n\n待整理。\n- 新条目\n"
    assert subjects(ark_server.vault)[0] == "ark(unknown): write 收件箱.md"


def test_manual_edits_to_the_target_are_snapshotted_before_the_write(ark_server):
    note = ark_server.vault / "收件箱.md"
    note.write_text("# 收件箱\n\n手动加的一行。\n", encoding="utf-8", newline="\n")

    ark_server.text("write", path="收件箱.md", content="- 追加\n", mode="append")

    log = subjects(ark_server.vault)
    assert log[0] == "ark(unknown): write 收件箱.md"
    assert log[1] != "initial notes"  # a snapshot commit sits between
    assert git(ark_server.vault, "show", "HEAD~1:收件箱.md") == "# 收件箱\n\n手动加的一行。"
    assert note.read_text(encoding="utf-8") == "# 收件箱\n\n手动加的一行。\n- 追加\n"


def test_untracked_target_is_snapshotted_too(ark_server):
    note = ark_server.vault / "草稿.md"
    note.write_text("手写草稿\n", encoding="utf-8", newline="\n")

    ark_server.text("write", path="草稿.md", content="接着写\n", mode="append")

    assert git(ark_server.vault, "show", "HEAD~1:草稿.md") == "手写草稿"


def test_clean_target_gets_no_snapshot_commit(ark_server):
    ark_server.text("write", path="收件箱.md", content="x", mode="append")

    assert subjects(ark_server.vault)[1] == "initial notes"


def test_uncommitted_changes_in_other_files_stay_uncommitted(ark_server):
    other = ark_server.vault / "笔记/方舟计划.md"
    other.write_text("改过但没提交\n", encoding="utf-8", newline="\n")
    fresh = ark_server.vault / "新文件.md"
    fresh.write_text("未跟踪\n", encoding="utf-8", newline="\n")

    ark_server.text("write", path="收件箱.md", content="x", mode="append")

    status = git(ark_server.vault, "status", "--porcelain", "--untracked-files=all", "-z").split("\0")
    assert "M 笔记/方舟计划.md" in status  # helper strips the leading space of the first entry
    assert "?? 新文件.md" in status
    assert other.read_text(encoding="utf-8") == "改过但没提交\n"
