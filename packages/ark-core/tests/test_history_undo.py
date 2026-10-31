"""`history` and `undo`, observed through tool results, vault files and `git log`."""

import subprocess


def git(vault, *args: str) -> str:
    out = subprocess.run(
        ["git", "-c", "user.name=user", "-c", "user.email=user@example.com", *args],
        cwd=vault,
        check=True,
        capture_output=True,
    )
    return out.stdout.decode("utf-8").strip()


def subjects(vault) -> list[str]:
    """Commit subjects, newest first."""
    return git(vault, "log", "--format=%s").splitlines()


def sha_of(vault, rev: str = "HEAD") -> str:
    return git(vault, "rev-parse", rev)


def read(vault, rel: str) -> str:
    return (vault / rel).read_text(encoding="utf-8")


def manual_commit(vault, rel: str, text: str) -> None:
    """A commit the user makes by hand, not through Ark."""
    (vault / rel).write_text(text, encoding="utf-8", newline="\n")
    git(vault, "add", "--", rel)
    git(vault, "commit", "-q", "-m", f"manual edit of {rel}")


def test_history_lists_only_ark_commits_newest_first(ark_server):
    ark_server.text("write", path="收件箱.md", content="- 一\n", mode="append", host="claude-code")
    manual_commit(ark_server.vault, "笔记/读书/三体.md", "# 三体\n\n手动改。\n")
    ark_server.text("write", path="笔记/新想法.md", content="# 新想法\n", mode="create")

    listing = ark_server.text("history").splitlines()

    assert len(listing) == 2
    assert "ark(unknown): write 笔记/新想法.md" in listing[0]
    assert "ark(claude-code): write 收件箱.md" in listing[1]
    assert listing[0].startswith(sha_of(ark_server.vault)[:8])


def test_history_filters_by_path(ark_server):
    ark_server.text("write", path="收件箱.md", content="- 一\n", mode="append")
    ark_server.text("write", path="笔记/新想法.md", content="# 新想法\n", mode="create")
    ark_server.text("write", path="收件箱.md", content="- 二\n", mode="append")

    listing = ark_server.text("history", path="收件箱.md").splitlines()

    assert len(listing) == 2
    assert all("收件箱.md" in line for line in listing)


def test_history_path_may_be_a_directory(ark_server):
    ark_server.text("write", path="收件箱.md", content="- 一\n", mode="append")
    ark_server.text("write", path="笔记/新想法.md", content="# 新想法\n", mode="create")

    listing = ark_server.text("history", path="笔记").splitlines()

    assert len(listing) == 1
    assert "笔记/新想法.md" in listing[0]


def test_history_path_outside_the_vault_is_refused(ark_server):
    assert ark_server.call("history", path="../外面.md").is_error
