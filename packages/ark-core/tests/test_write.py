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
