"""`checkpoint`, `resume` and `threads`, observed through tool results, vault files and `git log`."""

import subprocess

import pytest

SECTIONS = ["当前假设", "未决问题", "待定决策", "下一步", "已确认"]


def git(vault, *args: str) -> str:
    out = subprocess.run(
        ["git", "-c", "user.name=user", "-c", "user.email=user@example.com", *args],
        cwd=vault,
        check=True,
        capture_output=True,
    )
    return out.stdout.decode("utf-8").strip()


def subjects(vault) -> list[str]:
    return git(vault, "log", "--format=%s").splitlines()


def head(vault) -> str:
    return git(vault, "rev-parse", "HEAD")


def thread_file(vault, slug: str) -> str:
    return (vault / "ark" / "threads" / f"{slug}.md").read_text(encoding="utf-8")


def ok(server, tool: str, **arguments) -> dict:
    """Call a tool that returns an object; fails the test if the tool errored."""
    result = server.call(tool, **arguments)
    assert not result.is_error, result.content
    return result.structured_content


def refused(server, tool: str, **arguments) -> str:
    result = server.call(tool, **arguments)
    assert result.is_error, result.content
    return result.content[0].text


def test_checkpoint_creates_thread_file_and_one_commit(ark_server):
    vault = ark_server.vault
    before = len(subjects(vault))

    saved = ok(
        ark_server,
        "checkpoint",
        thread="ark-design",
        title="Ark 设计",
        state_patch={"当前假设": "- loop 放在 ark-agent", "下一步": "- 写 M0"},
        host="claude-code",
    )

    text = thread_file(vault, "ark-design")
    front, _, body = text.removeprefix("---\n").partition("\n---\n")
    keys = [line.split(":", 1)[0] for line in front.splitlines()]
    assert keys == ["thread", "title", "status", "updated", "updated_by"]
    assert "thread: ark-design" in front
    assert "title: Ark 设计" in front
    assert "status: active" in front
    assert "updated_by: claude-code" in front
    assert [line[3:] for line in body.splitlines() if line.startswith("## ")] == SECTIONS
    assert "- loop 放在 ark-agent" in body
    assert "- 写 M0" in body
    assert saved["rev"]
    assert saved["commit"] == head(vault)
    assert len(subjects(vault)) == before + 1
    assert subjects(vault)[0] == "ark(claude-code): checkpoint ark-design"


def test_checkpoint_host_defaults_to_unknown(ark_server):
    ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "- 一"})

    assert subjects(ark_server.vault)[0] == "ark(unknown): checkpoint t"
    assert "updated_by: unknown" in thread_file(ark_server.vault, "t")


def test_state_patch_overwrites_only_the_given_sections(ark_server):
    first = ok(
        ark_server,
        "checkpoint",
        thread="t",
        state_patch={"当前假设": "假设一", "未决问题": "问题一", "已确认": "结论一"},
    )

    ok(ark_server, "checkpoint", thread="t", base_rev=first["rev"], state_patch={"未决问题": "问题二"})

    resumed = ok(ark_server, "resume", thread="t")
    assert resumed["state"] == {
        "当前假设": "假设一",
        "未决问题": "问题二",
        "待定决策": "",
        "下一步": "",
        "已确认": "结论一",
    }


@pytest.mark.parametrize("existing", [False, True])
def test_unknown_section_name_is_refused_without_writing_or_committing(ark_server, existing):
    vault = ark_server.vault
    base = None
    if existing:
        base = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "旧"})["rev"]
    commits = subjects(vault)

    message = refused(ark_server, "checkpoint", thread="t", base_rev=base, state_patch={"下一步": "新", "备注": "x"})

    assert "备注" in message
    assert subjects(vault) == commits
    if existing:
        assert "旧" in thread_file(vault, "t") and "新" not in thread_file(vault, "t")
    else:
        assert not (vault / "ark").exists()


def test_title_and_status_change_frontmatter_and_status_alone_needs_no_patch(ark_server):
    first = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "- 一"})

    second = ok(ark_server, "checkpoint", thread="t", base_rev=first["rev"], title="新标题", status="parked")

    text = thread_file(ark_server.vault, "t")
    assert "title: 新标题" in text
    assert "status: parked" in text
    assert "- 一" in text
    assert second["rev"] != first["rev"]


def test_status_must_be_active_parked_or_done(ark_server):
    commits = subjects(ark_server.vault)

    refused(ark_server, "checkpoint", thread="t", status="archived")

    assert subjects(ark_server.vault) == commits


def test_rev_changes_with_content_and_is_the_same_in_checkpoint_and_resume(ark_server):
    first = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "一"})
    assert ok(ark_server, "resume", thread="t")["rev"] == first["rev"]
    assert ok(ark_server, "resume", thread="t")["rev"] == first["rev"]  # reading does not change it

    second = ok(ark_server, "checkpoint", thread="t", base_rev=first["rev"], state_patch={"下一步": "二"})

    assert second["rev"] != first["rev"]
    assert ok(ark_server, "resume", thread="t")["rev"] == second["rev"]


def test_checkpoint_on_existing_thread_without_the_current_rev_never_changes_the_thread(ark_server):
    vault = ark_server.vault
    first = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "一"})
    content = thread_file(vault, "t")

    wrong = ok(ark_server, "checkpoint", thread="t", base_rev="0000", state_patch={"下一步": "二"})
    missing = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "三"})

    assert wrong["status"] == missing["status"] == "pending"
    assert thread_file(vault, "t") == content
    assert ok(ark_server, "resume", thread="t")["rev"] == first["rev"]


def test_resume_without_active_threads_returns_an_empty_checkpoint(ark_server):
    resumed = ok(ark_server, "resume")

    assert resumed["thread"] is None
    assert resumed["state"] is None
    assert resumed["rev"] is None
    assert resumed["candidates"] == []


def test_resume_with_exactly_one_active_thread_returns_it(ark_server):
    saved = ok(ark_server, "checkpoint", thread="solo", title="独行", state_patch={"当前假设": "只有一个"})

    resumed = ok(ark_server, "resume")

    assert resumed["thread"]["slug"] == "solo"
    assert resumed["thread"]["title"] == "独行"
    assert resumed["thread"]["status"] == "active"
    assert resumed["state"]["当前假设"] == "只有一个"
    assert resumed["rev"] == saved["rev"]


def test_resume_with_several_active_threads_lists_them_and_picks_none(ark_server):
    ok(ark_server, "checkpoint", thread="a", title="话题甲", state_patch={"当前假设": "甲的秘密内容"})
    ok(ark_server, "checkpoint", thread="b", title="话题乙", state_patch={"当前假设": "乙的秘密内容"})

    resumed = ok(ark_server, "resume")

    assert resumed["thread"] is None
    assert resumed["state"] is None
    assert resumed["rev"] is None
    assert {c["slug"]: c["title"] for c in resumed["candidates"]} == {"a": "话题甲", "b": "话题乙"}
    assert "秘密内容" not in str(resumed)


def test_parked_and_done_threads_are_not_auto_selected(ark_server):
    only = ok(ark_server, "checkpoint", thread="live", state_patch={"下一步": "活着"})
    parked = ok(ark_server, "checkpoint", thread="p", state_patch={"下一步": "搁置"})
    done = ok(ark_server, "checkpoint", thread="d", state_patch={"下一步": "完成"})
    ok(ark_server, "checkpoint", thread="p", base_rev=parked["rev"], status="parked")
    ok(ark_server, "checkpoint", thread="d", base_rev=done["rev"], status="done")

    resumed = ok(ark_server, "resume")

    assert resumed["thread"]["slug"] == "live"
    assert resumed["rev"] == only["rev"]


def test_resume_with_only_parked_threads_returns_an_empty_checkpoint(ark_server):
    saved = ok(ark_server, "checkpoint", thread="p", state_patch={"下一步": "搁置"})
    ok(ark_server, "checkpoint", thread="p", base_rev=saved["rev"], status="parked")

    resumed = ok(ark_server, "resume")

    assert resumed["thread"] is None
    assert resumed["candidates"] == []


def test_resume_by_name_returns_that_thread_whatever_its_status(ark_server):
    ok(ark_server, "checkpoint", thread="a", state_patch={"下一步": "甲"})
    ok(ark_server, "checkpoint", thread="b", state_patch={"下一步": "乙"})
    saved = ok(ark_server, "checkpoint", thread="c", state_patch={"下一步": "丙"})
    ok(ark_server, "checkpoint", thread="c", base_rev=saved["rev"], status="done")

    assert ok(ark_server, "resume", thread="b")["state"]["下一步"] == "乙"
    done = ok(ark_server, "resume", thread="c")
    assert done["thread"]["status"] == "done"
    assert done["state"]["下一步"] == "丙"


def test_resume_of_an_unknown_thread_is_an_error(ark_server):
    assert "nope" in refused(ark_server, "resume", thread="nope")


def test_threads_lists_active_by_default_with_status_time_and_host(ark_server):
    ok(ark_server, "checkpoint", thread="a", title="话题甲", state_patch={"下一步": "甲"}, host="claude-code")
    ok(ark_server, "checkpoint", thread="b", title="话题乙", state_patch={"下一步": "乙"}, host="dsh")
    saved = ok(ark_server, "checkpoint", thread="c", title="话题丙", state_patch={"下一步": "丙"})
    ok(ark_server, "checkpoint", thread="c", base_rev=saved["rev"], status="parked")

    listed = ok(ark_server, "threads")["result"]

    assert {t["slug"] for t in listed} == {"a", "b"}
    by_slug = {t["slug"]: t for t in listed}
    assert by_slug["a"]["title"] == "话题甲"
    assert by_slug["a"]["status"] == "active"
    assert by_slug["a"]["updated_by"] == "claude-code"
    assert by_slug["b"]["updated_by"] == "dsh"
    assert by_slug["a"]["updated"]
    assert [t["slug"] for t in ok(ark_server, "threads", status="parked")["result"]] == ["c"]
    assert ok(ark_server, "threads", status="done")["result"] == []


def test_threads_with_no_thread_directory_is_empty(ark_server):
    assert ok(ark_server, "threads")["result"] == []


@pytest.mark.parametrize("slug", ["a/b", "a\\b", "..", "../x", "..\\x", ".hidden", ".", "", "a b", "A", "x.md"])
def test_slug_outside_the_character_set_is_refused_without_a_commit(ark_server, slug):
    vault = ark_server.vault
    commits, status = subjects(vault), git(vault, "status", "--porcelain", "-uall")

    refused(ark_server, "checkpoint", thread=slug, state_patch={"下一步": "越界"})
    refused(ark_server, "resume", thread=slug)

    assert subjects(vault) == commits
    assert not (vault / "ark").exists()
    assert git(vault, "status", "--porcelain", "-uall") == status


def test_history_lists_checkpoints_and_undo_restores_the_old_content_with_a_new_rev(ark_server):
    vault = ark_server.vault
    first = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "旧"}, host="dsh")
    second = ok(ark_server, "checkpoint", thread="t", base_rev=first["rev"], state_patch={"下一步": "新"})

    listing = ark_server.text("history").splitlines()
    assert "ark(unknown): checkpoint t" in listing[0]
    assert "ark(dsh): checkpoint t" in listing[1]

    ark_server.text("undo", commit=listing[0].split("\t")[0])

    resumed = ok(ark_server, "resume", thread="t")
    assert resumed["state"]["下一步"] == "旧"
    assert resumed["rev"] != second["rev"]


def test_undo_of_the_first_checkpoint_removes_the_thread(ark_server):
    ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "一"})
    sha = ark_server.text("history").splitlines()[0].split("\t")[0]

    ark_server.text("undo", commit=sha)

    assert ok(ark_server, "threads")["result"] == []
    refused(ark_server, "resume", thread="t")


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("read", {"path": "ark/threads/t.md"}),
        ("write", {"path": "ark/threads/t.md", "content": "x", "mode": "overwrite"}),
        ("patch", {"path": "ark/threads/t.md", "find": "a", "replace": "b"}),
        ("history", {"path": "ark/threads/t.md"}),
    ],
)
def test_generic_tools_still_refuse_the_thread_files(ark_server, tool, arguments):
    ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "私有断点"})
    commits = subjects(ark_server.vault)

    message = refused(ark_server, tool, **arguments)

    assert "私有断点" not in message
    assert subjects(ark_server.vault) == commits


def test_note_search_never_returns_thread_files(ark_server):
    ok(ark_server, "checkpoint", thread="t", state_patch={"当前假设": "黑暗森林与断点"})

    found = ark_server.call("search", query="黑暗森林").structured_content["result"]

    assert [h["path"] for h in found] == ["笔记/读书/三体.md"]
    assert ark_server.call("search", query="断点").structured_content["result"] == []


def pending_files(vault, slug: str) -> list:
    folder = vault / "ark" / "threads" / f"{slug}.pending"
    return sorted(folder.glob("*.md")) if folder.is_dir() else []


def test_checkpoint_with_the_current_rev_reports_saved(ark_server):
    first = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "一"})
    second = ok(ark_server, "checkpoint", thread="t", base_rev=first["rev"], state_patch={"下一步": "二"})

    assert first["status"] == "saved"
    assert second["status"] == "saved"
    assert "merge" not in second["message"]
    assert pending_files(ark_server.vault, "t") == []


def test_stale_base_rev_becomes_pending_and_leaves_the_thread_untouched(ark_server):
    vault = ark_server.vault
    first = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "先到"}, host="claude-code")
    ok(ark_server, "checkpoint", thread="t", base_rev=first["rev"], state_patch={"下一步": "先到二"}, host="claude-code")
    content, commits = thread_file(vault, "t"), subjects(vault)

    late = ok(ark_server, "checkpoint", thread="t", base_rev=first["rev"], state_patch={"未决问题": "后到的问题"}, host="dsh")

    assert late["status"] == "pending"
    assert "merge" in late["message"]
    assert thread_file(vault, "t") == content
    assert late["rev"] == ok(ark_server, "resume", thread="t")["rev"]
    [file] = pending_files(vault, "t")
    assert file.stem == late["pending_id"]
    assert file.stem.endswith("-dsh")
    text = file.read_text(encoding="utf-8")
    assert f"base_rev: {first['rev']}" in text
    assert "host: dsh" in text
    assert "## 未决问题\n\n后到的问题" in text
    assert "先到" not in text
    assert len(subjects(vault)) == len(commits) + 1
    assert subjects(vault)[0] == "ark(dsh): checkpoint t (pending)"
    assert late["commit"] == head(vault)
    assert git(vault, "status", "--porcelain", "-uall", "--", "ark") == ""


def test_missing_base_rev_on_an_existing_thread_becomes_pending(ark_server):
    vault = ark_server.vault
    ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "原有"})
    content = thread_file(vault, "t")

    late = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "没带 rev"})

    assert late["status"] == "pending"
    assert thread_file(vault, "t") == content
    [file] = pending_files(vault, "t")
    assert "没带 rev" in file.read_text(encoding="utf-8")


def test_pending_keeps_a_requested_title_and_status_change(ark_server):
    first = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "一"})
    ok(ark_server, "checkpoint", thread="t", base_rev=first["rev"], state_patch={"下一步": "二"})

    ok(ark_server, "checkpoint", thread="t", base_rev=first["rev"], title="新标题", status="parked")

    assert "title: 新标题" not in thread_file(ark_server.vault, "t")
    text = pending_files(ark_server.vault, "t")[0].read_text(encoding="utf-8")
    assert "title: 新标题" in text
    assert "status: parked" in text


def test_a_new_thread_ignores_base_rev(ark_server):
    saved = ok(ark_server, "checkpoint", thread="t", base_rev="abc123", state_patch={"下一步": "新建"})

    assert saved["status"] == "saved"
    assert "新建" in thread_file(ark_server.vault, "t")
    assert pending_files(ark_server.vault, "t") == []


def stale_pending(ark_server, slug="t", host="dsh"):
    """A thread saved twice, then a late update on the first rev: returns (current rev, pending id)."""
    first = ok(ark_server, "checkpoint", thread=slug, state_patch={"下一步": "一"}, host="claude-code")
    second = ok(ark_server, "checkpoint", thread=slug, base_rev=first["rev"], state_patch={"下一步": "二"}, host="claude-code")
    late = ok(ark_server, "checkpoint", thread=slug, base_rev=first["rev"], state_patch={"未决问题": "后到"}, host=host)
    return second["rev"], late["pending_id"]


def test_resume_returns_each_pending_update_with_id_host_time_and_a_merge_hint(ark_server):
    rev, pending_id = stale_pending(ark_server)

    resumed = ok(ark_server, "resume", thread="t")

    [pending] = resumed["pending"]
    assert pending["id"] == pending_id
    assert pending["host"] == "dsh"
    assert pending["created"]
    assert pending["state_patch"] == {"未决问题": "后到"}
    assert "merge" in resumed["pending_hint"]
    assert resumed["rev"] == rev


def test_resume_without_pending_has_no_pending_hint(ark_server):
    ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "一"})

    resumed = ok(ark_server, "resume", thread="t")

    assert resumed["pending"] == []
    assert resumed["pending_hint"] == ""


def test_threads_shows_the_pending_count_per_thread(ark_server):
    stale_pending(ark_server, "a")
    ok(ark_server, "checkpoint", thread="b", state_patch={"下一步": "乙"})

    by_slug = {t["slug"]: t for t in ok(ark_server, "threads")["result"]}

    assert by_slug["a"]["pending"] == "1"
    assert by_slug["b"]["pending"] == "0"


def test_merging_with_the_current_rev_and_resolves_is_one_commit_that_deletes_the_pending_file(ark_server):
    vault = ark_server.vault
    rev, pending_id = stale_pending(ark_server)
    commits = subjects(vault)

    merged = ok(ark_server, "checkpoint", thread="t", base_rev=rev, state_patch={"下一步": "二", "未决问题": "后到"}, resolves=[pending_id], host="merger")

    assert merged["status"] == "saved"
    assert len(subjects(vault)) == len(commits) + 1
    assert pending_files(vault, "t") == []
    assert "后到" in thread_file(vault, "t")
    changed = sorted(git(vault, "show", "--name-status", "--format=", "HEAD").splitlines())
    assert changed == sorted([f"D\tark/threads/t.pending/{pending_id}.md", "M\tark/threads/t.md"])
    assert ok(ark_server, "resume", thread="t")["pending"] == []
    assert git(vault, "status", "--porcelain", "-uall", "--", "ark") == ""


def test_resolves_is_ignored_when_base_rev_is_stale(ark_server):
    vault = ark_server.vault
    _, pending_id = stale_pending(ark_server)
    content = thread_file(vault, "t")

    again = ok(ark_server, "checkpoint", thread="t", base_rev="0000", state_patch={"下一步": "三"}, resolves=[pending_id])

    assert again["status"] == "pending"
    assert thread_file(vault, "t") == content
    assert len(pending_files(vault, "t")) == 2
    assert pending_id in {p.stem for p in pending_files(vault, "t")}


def test_resolving_an_unknown_pending_id_is_an_error_and_changes_nothing(ark_server):
    vault = ark_server.vault
    rev, _ = stale_pending(ark_server)
    content, commits = thread_file(vault, "t"), subjects(vault)

    message = refused(ark_server, "checkpoint", thread="t", base_rev=rev, state_patch={"下一步": "三"}, resolves=["20990101-000000-nobody"])

    assert "20990101-000000-nobody" in message
    assert thread_file(vault, "t") == content
    assert subjects(vault) == commits


@pytest.mark.parametrize("bad", ["../t", "a/b", "a\\b", "..", ".", "", "A", "x.md", ".hidden", "a b", "x" * 129])
def test_resolves_ids_outside_the_character_set_are_refused(ark_server, bad):
    vault = ark_server.vault
    rev, pending_id = stale_pending(ark_server)
    content, commits = thread_file(vault, "t"), subjects(vault)

    refused(ark_server, "checkpoint", thread="t", base_rev=rev, state_patch={"下一步": "三"}, resolves=[pending_id, bad])

    assert thread_file(vault, "t") == content
    assert subjects(vault) == commits
    assert len(pending_files(vault, "t")) == 1


def test_after_undoing_a_saved_checkpoint_the_old_rev_is_stale(ark_server):
    vault = ark_server.vault
    first = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "一"})
    second = ok(ark_server, "checkpoint", thread="t", base_rev=first["rev"], state_patch={"下一步": "二"})
    ark_server.text("undo", commit=ark_server.text("history").splitlines()[0].split("\t")[0])

    late = ok(ark_server, "checkpoint", thread="t", base_rev=second["rev"], state_patch={"下一步": "三"})

    assert late["status"] == "pending"
    assert "二" not in thread_file(vault, "t")
    assert "三" not in thread_file(vault, "t")
    assert len(pending_files(vault, "t")) == 1


def test_two_clients_on_the_same_rev_checkpointing_at_once_save_exactly_one(ark_server):
    from concurrent.futures import ThreadPoolExecutor

    vault = ark_server.vault
    first = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "一"})

    def client(host: str) -> dict:
        return ok(ark_server, "checkpoint", thread="t", base_rev=first["rev"], state_patch={"下一步": f"来自{host}"}, host=host)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(client, ["a", "b"]))

    assert sorted(r["status"] for r in results) == ["pending", "saved"]
    winner = "a" if results[0]["status"] == "saved" else "b"
    loser = "b" if winner == "a" else "a"
    assert f"来自{winner}" in thread_file(vault, "t")
    [file] = pending_files(vault, "t")
    assert f"来自{loser}" in file.read_text(encoding="utf-8")
    assert git(vault, "status", "--porcelain", "-uall", "--", "ark") == ""
    assert git(vault, "ls-files", "ark/threads").count(".pending/") == 1


def test_a_client_on_another_host_sees_the_same_thread_and_rev(ark_server):
    saved = ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "一"}, host="claude-code")

    resumed = ok(ark_server, "resume", thread="t")

    assert resumed["rev"] == saved["rev"]
    assert resumed["state"]["下一步"] == "一"


def test_note_search_never_returns_pending_files(ark_server):
    ok(ark_server, "checkpoint", thread="t", state_patch={"下一步": "一"})
    ok(ark_server, "checkpoint", thread="t", state_patch={"当前假设": "黑暗森林与断点"})

    assert ark_server.call("search", query="断点").structured_content["result"] == []
    found = ark_server.call("search", query="黑暗森林").structured_content["result"]
    assert [h["path"] for h in found] == ["笔记/读书/三体.md"]
