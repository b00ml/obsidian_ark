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


def test_history_limit_keeps_the_newest_commits(ark_server):
    for n in range(3):
        ark_server.text("write", path="收件箱.md", content=f"- {n}\n", mode="append")

    listing = ark_server.text("history", limit=2).splitlines()

    assert len(listing) == 2
    assert listing[0].startswith(sha_of(ark_server.vault)[:8])


def test_history_defaults_to_twenty_commits(ark_server):
    for n in range(21):
        ark_server.text("write", path="收件箱.md", content=f"- {n}\n", mode="append")

    assert len(ark_server.text("history").splitlines()) == 20


def test_history_limit_counts_ark_commits_not_manual_ones(ark_server):
    ark_server.text("write", path="收件箱.md", content="- 一\n", mode="append")
    manual_commit(ark_server.vault, "笔记/读书/三体.md", "# 三体\n\n手动一。\n")
    manual_commit(ark_server.vault, "笔记/读书/三体.md", "# 三体\n\n手动二。\n")

    assert len(ark_server.text("history", limit=1).splitlines()) == 1


def test_history_diff_shows_each_commits_change(ark_server):
    ark_server.text("write", path="收件箱.md", content="- 一\n", mode="append")
    ark_server.text("write", path="笔记/新想法.md", content="# 新想法\n", mode="create")

    plain = ark_server.text("history")
    with_diff = ark_server.text("history", diff=True)

    assert "+- 一" not in plain
    assert "+- 一" in with_diff
    assert "+# 新想法" in with_diff
    # the newest commit comes first, each followed by its own patch
    assert with_diff.index("write 笔记/新想法.md") < with_diff.index("+# 新想法")
    assert with_diff.index("+# 新想法") < with_diff.index("write 收件箱.md")
    assert with_diff.index("write 收件箱.md") < with_diff.index("+- 一")


def test_undo_restores_content_with_a_new_commit(ark_server):
    vault = ark_server.vault
    original = read(vault, "收件箱.md")
    ark_server.text("write", path="收件箱.md", content="# 改写\n", mode="overwrite")
    written = sha_of(vault)
    before = subjects(vault)

    ark_server.text("undo", commit=written[:8], host="claude-code")

    assert read(vault, "收件箱.md") == original
    after = subjects(vault)
    assert after[1:] == before  # nothing rewritten, one commit added on top
    assert after[0].startswith("ark(claude-code): undo ")
    assert git(vault, "status", "--porcelain", "--", "收件箱.md") == ""
    assert sha_of(vault, written) == written  # the undone commit is still reachable


def test_undoing_an_undo_restores_the_written_content(ark_server):
    vault = ark_server.vault
    ark_server.text("write", path="收件箱.md", content="# 改写\n", mode="overwrite")
    ark_server.text("undo", commit=sha_of(vault))

    ark_server.text("undo", commit=sha_of(vault))

    assert read(vault, "收件箱.md") == "# 改写\n"


def test_undo_refuses_commits_that_ark_did_not_make(ark_server):
    vault = ark_server.vault
    manual_commit(vault, "收件箱.md", "手动改\n")
    before = subjects(vault)

    result = ark_server.call("undo", commit=sha_of(vault))

    assert result.is_error
    assert subjects(vault) == before
    assert read(vault, "收件箱.md") == "手动改\n"


def test_undo_rejects_unknown_and_malformed_commit_ids(ark_server):
    before = subjects(ark_server.vault)

    assert ark_server.call("undo", commit="deadbeef").is_error
    assert ark_server.call("undo", commit="--abort").is_error
    assert ark_server.call("undo", commit="HEAD").is_error
    assert subjects(ark_server.vault) == before


def test_range_undo_restores_the_state_before_the_range(ark_server):
    vault = ark_server.vault
    ark_server.text("write", path="收件箱.md", content="- 范围前\n", mode="append")
    start = sha_of(vault)
    ark_server.text("write", path="收件箱.md", content="- 一\n", mode="append")
    first = sha_of(vault)
    ark_server.text("write", path="笔记/新想法.md", content="# 新想法\n", mode="create")
    ark_server.text("write", path="收件箱.md", content="- 二\n", mode="append")
    last = sha_of(vault)
    before = subjects(vault)

    ark_server.text("undo", **{"from": first, "to": last})

    assert read(vault, "收件箱.md") == "# 收件箱\n\n待整理。\n- 范围前\n"
    assert not (vault / "笔记/新想法.md").exists()
    after = subjects(vault)
    assert after[3:] == before  # three new commits on top, history untouched
    # newest to oldest: the last write is reverted first, so it is the oldest of the three undos
    assert [s.split(" ")[2] for s in after[:3]] == [first[:8], sha_of(vault, "HEAD~4")[:8], last[:8]]
    assert sha_of(vault, "HEAD~3") == last
    assert start in git(vault, "rev-list", "HEAD")
