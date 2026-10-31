"""Regressions from the M0 code review (M1-M7), observed through tools, vault files and git."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from test_history_undo import git, manual_commit, read, sha_of, subjects


def status(vault, *paths: str) -> str:
    return git(vault, "-c", "core.quotepath=false", "status", "--porcelain", "--", *paths)


def install_failing_commit_hook(vault) -> None:
    hook = vault / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)


# M1: undo must not commit what the user had staged.
def test_undo_leaves_users_prestaged_files_alone(ark_server):
    vault = ark_server.vault
    ark_server.text("write", path="笔记/方舟计划.md", content="第五行：复盘\n", mode="append")
    target = sha_of(vault)
    (vault / "收件箱.md").write_text("# 收件箱\n\n用户暂存的改动。\n", encoding="utf-8", newline="\n")
    git(vault, "add", "--", "收件箱.md")

    ark_server.text("undo", commit=target)

    assert git(vault, "-c", "core.quotepath=false", "show", "--name-only", "--format=", "HEAD").splitlines() == ["笔记/方舟计划.md"]
    assert git(vault, "-c", "core.quotepath=false", "diff", "--cached", "--name-only").splitlines() == ["收件箱.md"]
    assert "用户暂存的改动" in read(vault, "收件箱.md")


# M2: a snapshot of the user's uncommitted edits is the user's work, not an Ark operation.
def snapshot_scenario(ark_server):
    vault = ark_server.vault
    ark_server.text("write", path="笔记/新想法.md", content="# 新想法\n", mode="create")
    first = sha_of(vault)
    (vault / "收件箱.md").write_text("# 收件箱\n\n手改。\n", encoding="utf-8", newline="\n")
    ark_server.text("write", path="收件箱.md", content="- 二\n", mode="append")
    snapshot = sha_of(vault, "HEAD~1")
    assert "snapshot" in git(vault, "log", "-1", "--format=%s", snapshot)
    return first, snapshot, sha_of(vault)


def test_history_does_not_list_snapshots(ark_server):
    snapshot_scenario(ark_server)

    listing = ark_server.text("history").splitlines()

    assert len(listing) == 2
    assert not any("snapshot" in line for line in listing)


def test_undo_refuses_a_snapshot_commit(ark_server):
    _, snapshot, _ = snapshot_scenario(ark_server)
    before = subjects(ark_server.vault)

    result = ark_server.call("undo", commit=snapshot)

    assert result.is_error
    assert subjects(ark_server.vault) == before


def test_range_undo_skips_snapshots(ark_server):
    vault = ark_server.vault
    first, _, last = snapshot_scenario(ark_server)

    ark_server.text("undo", **{"from": first, "to": last})

    assert not (vault / "笔记/新想法.md").exists()
    assert read(vault, "收件箱.md") == "# 收件箱\n\n手改。\n"


# M3: a failed operation leaves neither half-written files nor staged changes.
def test_failed_commit_restores_overwritten_file(ark_server):
    vault = ark_server.vault
    original = read(vault, "收件箱.md")
    before = subjects(vault)
    install_failing_commit_hook(vault)

    result = ark_server.call("write", path="收件箱.md", content="新内容\n", mode="overwrite")

    assert result.is_error
    assert read(vault, "收件箱.md") == original
    assert status(vault, "收件箱.md") == ""
    assert git(vault, "-c", "core.quotepath=false", "diff", "--cached", "--name-only") == ""
    assert subjects(vault) == before


def test_failed_commit_removes_created_file(ark_server):
    vault = ark_server.vault
    install_failing_commit_hook(vault)

    result = ark_server.call("write", path="笔记/新.md", content="# 新\n", mode="create")

    assert result.is_error
    assert not (vault / "笔记/新.md").exists()
    assert git(vault, "-c", "core.quotepath=false", "diff", "--cached", "--name-only") == ""


# M4: concurrent tool calls are serialized, each leaves exactly one commit.
def test_concurrent_writes_all_commit(ark_server):
    vault = ark_server.vault
    count = 8

    def create(i: int):
        return ark_server.call("write", path=f"笔记/并发{i}.md", content=f"# {i}\n", mode="create")

    with ThreadPoolExecutor(max_workers=count) as pool:
        results = list(pool.map(create, range(count)))

    assert [r.is_error for r in results] == [False] * count
    writes = [s for s in subjects(vault) if ": write 笔记/并发" in s]
    assert len(writes) == count
    assert status(vault, "笔记") == ""


# M5: the read-only directory is matched regardless of letter case.
def test_readonly_directory_ignores_letter_case(ark_server):
    vault = ark_server.vault

    result = ark_server.call("write", path="RAW/新.md", content="x\n", mode="create")

    assert result.is_error
    assert not (vault / "raw" / "新.md").exists()


# M6: a move that cannot finish must not have rewritten the backlinks.
def test_failed_move_leaves_backlinks_untouched(ark_server):
    vault = ark_server.vault
    manual_commit(vault, "笔记/引用.md", "见 [[三体]]\n")
    before = subjects(vault)

    result = ark_server.call("move", src="笔记/读书/三体.md", dst="收件箱.md/地球往事.md")

    assert result.is_error
    assert read(vault, "笔记/引用.md") == "见 [[三体]]\n"
    assert (vault / "笔记/读书/三体.md").exists()
    assert status(vault, "笔记", "收件箱.md") == ""
    assert subjects(vault) == before


# M7: a refused second `ark serve` must not touch the index of the vault it does not own.
def index_state(vault) -> dict[str, tuple[int, int]]:
    state_dir = vault / ".ark"
    return {
        p.name: (p.stat().st_size, p.stat().st_mtime_ns)
        for p in sorted(state_dir.iterdir())
        if p.name != "core.lock"
    }


def test_refused_second_serve_leaves_index_alone(ark_server):
    vault = ark_server.vault
    (vault / "笔记/只给第二个进程看的.md").write_text("# 新\n", encoding="utf-8", newline="\n")
    before = index_state(vault)

    second = subprocess.run(
        [sys.executable, "-m", "ark_core", "serve"],
        cwd=vault,
        capture_output=True,
        timeout=60,
    )

    assert second.returncode != 0
    assert index_state(vault) == before
