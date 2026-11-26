"""Collect issue 06 contracts over the real service: categories and tags.

Categories are Collect-local metadata: the definitions live in one reserved note
(`<data_dir>/collect/categories.md`, a frontmatter-only list), each entry references at
most one category **by name** (`category: <名|null>` in its frontmatter) plus free-form
`tags`. A rename rewrites the definitions and every referencing entry inside one request
operation (one git snapshot); a delete only nulls the references - entries, tags and
summary notes stay. The name `all` is an ordinary legal category name: selecting it is a
concrete filter, distinct from the frontend's no-filter state. Nothing here ever touches
a note outside the plugin's own data directory.
"""

import hashlib
import subprocess
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import yaml
from conftest import work_commits

ENTRIES = "/v1/plugins/collect/entries"
CATEGORIES = "/v1/plugins/collect/categories"
COLLECT_DIR = "Ark 工作区/collect"
CATEGORIES_NOTE = f"{COLLECT_DIR}/categories.md"

# A vault note no collect operation may ever touch, plus one collect-era summary note
# shape in the shared summary directory (collect writes notes there but never edits them).
DIARY_NOTE = "日记/2026-01-01.md"
DIARY_TEXT = "# 日记\n\n今天与采集无关。\n"
MANUAL_NOTE = "收件箱/采集/手动笔记-abc123.md"
MANUAL_TEXT = "---\nsource: https://example.com/manual\ntype: article\n---\n\n手动内容。\n"


@pytest.fixture
def server(start_serve):
    """The collect plugin's data seeded into git *before* the service can write to it.

    Committing after `start_serve` races the running service: the plugin scans at startup and
    commits `scheduler.md` on its own, and two `git commit`s in one worktree collide on
    `index.lock` (exit 128). It surfaced only under parallel load, so `start_serve` takes a
    `seed_commit` flag that commits the seeded files before the service starts.
    """
    return start_serve(toml='\n[plugins]\nenabled = ["collect"]\n',
                       files={DIARY_NOTE: DIARY_TEXT, MANUAL_NOTE: MANUAL_TEXT}, seed_commit=True)


def commit_count(server):
    """Work snapshots, not the schedule's own progress ticks (see `work_commits`)."""
    return work_commits(server.vault)


def commits_since(server, count):
    """Every path any commit after `count` touched, newest first."""
    out = subprocess.check_output(
        ["git", "-c", "core.quotepath=false", "log",
         f"--max-count={commit_count(server) - count}", "--pretty=format:", "--name-only"],
        cwd=server.vault, text=True, encoding="utf-8")
    return {line for line in out.splitlines() if line.strip()}


def frontmatter(server, rel):
    text = (server.vault / rel).read_text(encoding="utf-8")
    lines = text.splitlines()
    end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    return yaml.safe_load("\n".join(lines[1:end]))


def make_entry(http, url):
    result = http.post(ENTRIES, json={"url": url, "title": f"Entry {url}"})
    assert result.status_code == 200
    return result.json()["entry"]


def set_meta(http, entry_id, **meta):
    return http.patch(ENTRIES, json={"id": entry_id, "action": "set_meta", **meta})


def test_category_crud_rename_follows_entries_and_survives_reload(server, save_manifest):
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        entry = make_entry(http, "https://example.com/posts/meta-rename")
        entry_id = entry["id"]
        assert http.get(CATEGORIES).json() == {"categories": []}  # no file yet reads as none

        created = http.post(CATEGORIES, json={"name": "学习"})
        assert created.status_code == 200 and created.json() == {"categories": ["学习"]}
        second = http.post(CATEGORIES, json={"name": "工作"})
        assert second.json() == {"categories": ["学习", "工作"]}  # creation order is list order
        assert frontmatter(server, CATEGORIES_NOTE)["categories"] == ["学习", "工作"]
        before_meta = commit_count(server)

        meta = set_meta(http, entry_id, category="学习", tags=["python", "环境配置", "python"])
        assert meta.status_code == 200
        record = meta.json()["entry"]
        stored_meta = (record["category"], record["tags"])
        listed = http.get(ENTRIES).json()["entries"]
        listed_meta = next(item for item in listed if item["id"] == entry_id)
        file_meta = (listed_meta["category"], listed_meta["tags"])
        entry_props = frontmatter(server, f"{COLLECT_DIR}/{entry_id}.md")
        delta_meta = commit_count(server) - before_meta

        renamed = http.patch(CATEGORIES, json={"from": "学习", "to": "研究"})
        assert renamed.status_code == 200 and renamed.json() == {"categories": ["研究", "工作"]}
        after_rename = http.get(ENTRIES).json()["entries"]
        renamed_category = next(item["category"] for item in after_rename if item["id"] == entry_id)
        renamed_props = frontmatter(server, f"{COLLECT_DIR}/{entry_id}.md")
        renamed_stored = frontmatter(server, CATEGORIES_NOTE)["categories"]
        problems = http.get(ENTRIES).json()["problems"]
    assert stored_meta == ("学习", ["python", "环境配置"])  # dedup keeps first-seen order
    assert (listed_meta["category"], listed_meta["tags"]) == file_meta  # file is the authority
    assert entry_props["category"] == "学习" and entry_props["tags"] == ["python", "环境配置"]
    assert delta_meta == 1  # one set_meta is exactly one snapshot
    assert renamed_category == "研究"  # the entry reference follows the rename
    assert renamed_props["category"] == "研究"  # ...in the file, not just the answer
    assert renamed_props["tags"] == ["python", "环境配置"]  # untouched keys stay
    assert renamed_stored == ["研究", "工作"]  # position kept, list rewritten in place
    assert problems == []  # the reserved categories.md never surfaces as an entry problem

    server.restart()
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        reloaded = http.get(ENTRIES).json()["entries"]
        reload_categories = http.get(CATEGORIES).json()
    final = next(item for item in reloaded if item["id"] == entry_id)
    assert (final["category"], final["tags"]) == ("研究", ["python", "环境配置"])
    assert reload_categories == {"categories": ["研究", "工作"]}
    assert save_manifest({
        "stored_meta": list(stored_meta), "delta_meta": delta_meta,
        "renamed_category": renamed_category, "renamed_stored": renamed_stored,
        "problems": problems, "reloaded": [final["category"], final["tags"]],
        "reload_categories": reload_categories["categories"],
    }) == {
        "stored_meta": ["学习", ["python", "环境配置"]], "delta_meta": 1,
        "renamed_category": "研究", "renamed_stored": ["研究", "工作"],
        "problems": [], "reloaded": ["研究", ["python", "环境配置"]],
        "reload_categories": ["研究", "工作"],
    }


def test_category_delete_uncategorizes_entries_and_keeps_tags(server, save_manifest):
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        one = make_entry(http, "https://example.com/posts/delete-one")
        two = make_entry(http, "https://example.com/posts/delete-two")
        http.post(CATEGORIES, json={"name": "学习"})
        http.post(CATEGORIES, json={"name": "工作"})
        assert set_meta(http, one["id"], category="学习", tags=["keep-me"]).status_code == 200
        assert set_meta(http, two["id"], category="学习").status_code == 200
        notes_before = sorted(p.name for p in (server.vault / "收件箱/采集").glob("*.md"))
        before_delete = commit_count(server)

        deleted = http.request("DELETE", CATEGORIES, json={"name": "学习"})
        assert deleted.status_code == 200 and deleted.json() == {"categories": ["工作"]}
        listed = http.get(ENTRIES).json()["entries"]
        states = {item["id"]: (item["category"], item["tags"], item["status"]) for item in listed}
        one_props = frontmatter(server, f"{COLLECT_DIR}/{one['id']}.md")
        delta = commit_count(server) - before_delete
        notes_after = sorted(p.name for p in (server.vault / "收件箱/采集").glob("*.md"))
    assert states[one["id"]][0] is None and states[one["id"]][1] == ["keep-me"]  # tags survive
    assert states[two["id"]][0] is None
    assert all(state[2] in ("success", "failed") for state in states.values())  # entries alive
    assert one_props["category"] is None and one_props["tags"] == ["keep-me"]
    assert delta == 1  # the delete is exactly one snapshot for definitions and references
    assert notes_after == notes_before  # no summary note harmed
    assert save_manifest({
        "remaining": deleted.json()["categories"],
        "after_delete": [list(states[one["id"]]), list(states[two["id"]])],
        "file_category": one_props["category"], "delta": delta, "note_files": notes_after,
    }) == {
        "remaining": ["工作"],
        "after_delete": [[None, ["keep-me"], states[one["id"]][2]],
                         [None, states[two["id"]][1], states[two["id"]][2]]],
        "file_category": None, "delta": 1, "note_files": notes_after,
    }


def test_all_is_a_legal_category_name_like_any_other(server, save_manifest):
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        entry = make_entry(http, "https://example.com/posts/all-name")
        created = http.post(CATEGORIES, json={"name": "all"})
        assert created.status_code == 200 and created.json() == {"categories": ["all"]}
        meta = set_meta(http, entry["id"], category="all")
        assert meta.status_code == 200
        record = meta.json()["entry"]
        listed = http.get(ENTRIES).json()["entries"]
        stored = frontmatter(server, f"{COLLECT_DIR}/{entry['id']}.md")["category"]
    assert record["category"] == "all"
    assert next(item["category"] for item in listed if item["id"] == entry["id"]) == "all"
    assert stored == "all"  # the reserved filter word is an ordinary name on the service side
    assert save_manifest({"categories": ["all"], "entry_category": record["category"],
                          "file_category": stored}) == {
        "categories": ["all"], "entry_category": "all", "file_category": "all"}


def test_set_meta_refusals_and_noops_leave_state_and_history_alone(server, save_manifest):
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        entry = make_entry(http, "https://example.com/posts/meta-refusals")
        entry_id = entry["id"]
        http.post(CATEGORIES, json={"name": "学习"})
        assert set_meta(http, entry_id, category="学习", tags=["python"]).status_code == 200
        before = commit_count(server)

        def refusal(**meta):
            response = set_meta(http, entry_id, **meta)
            return [response.status_code, response.json().get("error")]

        refusals = {
            "no_keys": http.patch(ENTRIES, json={"id": entry_id, "action": "set_meta"}),
            "unknown_id": refusal(id="c-doesnotexist0", category="学习"),
            "unknown_category": refusal(category="不存在"),
            "blank_category": refusal(category="   "),
            "nonstring_category": refusal(category=3),
            "tags_not_list": refusal(tags="python"),
            "tags_blank_item": refusal(tags=["python", "   "]),
            "tags_nonstring_item": refusal(tags=["python", 2]),
        }
        refusals["no_keys"] = [refusals["no_keys"].status_code, refusals["no_keys"].json().get("error")]
        noop_same = set_meta(http, entry_id, category="学习", tags=["python"])
        noop_null_tags = set_meta(http, entry_id, tags=None)  # null = 不改
        delta = commit_count(server) - before
        listed = http.get(ENTRIES).json()["entries"]
        state = next(item for item in listed if item["id"] == entry_id)
    assert refusals["no_keys"] == [400, "set_meta takes category, tags, or both"]
    assert refusals["unknown_id"] == [400, "no collect entry with id c-doesnotexist0"]
    assert refusals["unknown_category"] == [400, "没有名为「不存在」的分类，请先创建"]
    assert all(code == 400 and error for code, error in
               (refusals[name] for name in ("blank_category", "nonstring_category",
                                            "tags_not_list", "tags_blank_item", "tags_nonstring_item")))
    assert noop_same.status_code == 200 and noop_null_tags.status_code == 200
    assert delta == 0  # refusals and no-ops write nothing
    assert (state["category"], state["tags"]) == ("学习", ["python"])  # the stored state survives them all
    assert save_manifest({
        "refusal_errors": refusals, "noop_status": [noop_same.status_code, noop_null_tags.status_code],
        "delta": delta, "state": [state["category"], state["tags"]],
    }) == {
        "refusal_errors": refusals, "noop_status": [200, 200], "delta": 0,
        "state": ["学习", ["python"]],
    }


def test_partial_meta_update_keeps_the_other_key_and_legacy_entries_parse(server, save_manifest):
    legacy_url = "https://legacy.example.com/posts/old-article"
    legacy_id = "c-" + hashlib.sha256(legacy_url.encode("utf-8")).hexdigest()[:12]
    # an issue-01..07 era note: no category or tags key at all
    legacy_note = (
        "---\n"
        f"id: {legacy_id}\n"
        f"url: {legacy_url}\n"
        "title: Old article\n"
        "source: article\n"
        "status: failed\n"
        "created_at: 2026-11-01T08:00:00+08:00\n"
        "summary: null\n"
        "note_path: null\n"
        "error: 页面需要登录才能查看，已拒绝返回内容\n"
        "---\n"
    )
    (server.vault / COLLECT_DIR).mkdir(parents=True, exist_ok=True)
    (server.vault / COLLECT_DIR / f"{legacy_id}.md").write_text(legacy_note, encoding="utf-8")
    # Not committed on purpose: this case is about the service *reading* an old-format note, and
    # it asserts no commit history. Committing here would race the running service's own writes
    # for `index.lock` - a collision that only shows up under parallel load.
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        listed = http.get(ENTRIES).json()
        legacy = next(item for item in listed["entries"] if item["id"] == legacy_id)
        assert (legacy["category"], legacy["tags"]) == (None, [])  # missing keys read as unset
        assert listed["problems"] == []

        fresh = make_entry(http, "https://example.com/posts/partial")
        assert http.post(CATEGORIES, json={"name": "学习"}).status_code == 200
        assert set_meta(http, fresh["id"], category=None).status_code == 200  # explicit uncategorized
        assert set_meta(http, fresh["id"], category="学习").status_code == 200
        only_tags = set_meta(http, fresh["id"], tags=["t1", "t2"])
        assert only_tags.status_code == 200
        record = only_tags.json()["entry"]
        props = frontmatter(server, f"{COLLECT_DIR}/{fresh['id']}.md")
    assert record["category"] == "学习" and record["tags"] == ["t1", "t2"]  # the other key stays
    assert props["category"] == "学习" and props["tags"] == ["t1", "t2"]
    assert save_manifest({"legacy": [legacy["category"], legacy["tags"]],
                          "kept": [record["category"], record["tags"]]}) == {
        "legacy": [None, []], "kept": ["学习", ["t1", "t2"]]}


def test_category_management_refusals(server, save_manifest):
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        http.post(CATEGORIES, json={"name": "学习"})
        http.post(CATEGORIES, json={"name": "工作"})
        before = commit_count(server)

        def create(name):
            response = http.post(CATEGORIES, json={"name": name})
            return [response.status_code, response.json().get("error")]

        def rename(body):
            response = http.patch(CATEGORIES, json=body)
            return [response.status_code, response.json().get("error")]

        def delete(name):
            response = http.request("DELETE", CATEGORIES, json={"name": name})
            return [response.status_code, response.json().get("error")]

        refusals = {
            "duplicate_create": create("学习"),
            "blank_create": create("   "),
            "nonstring_create": create(3),
            "too_long_create": create("长" * 81),
            "rename_unknown_from": rename({"from": "不存在", "to": "新名"}),
            "rename_to_duplicate": rename({"from": "学习", "to": "工作"}),
            "rename_blank_to": rename({"from": "学习", "to": "  "}),
            "rename_missing_keys": rename({"to": "新名"}),
            "delete_unknown": delete("不存在"),
            "delete_blank": delete("  "),
        }
        repeat_same = http.patch(CATEGORIES, json={"from": "学习", "to": "学习"})
        delta = commit_count(server) - before
        listed = http.get(CATEGORIES).json()
    assert refusals["duplicate_create"] == [400, "分类已存在：学习"]
    assert refusals["rename_to_duplicate"] == [400, "分类已存在：工作"]
    assert refusals["rename_unknown_from"][0] == 400
    assert all(refusals[name][0] == 400 and refusals[name][1] for name in refusals
               if name not in ("duplicate_create", "rename_to_duplicate"))
    assert repeat_same.status_code == 200  # renaming to the same name is an honest no-op
    assert repeat_same.json() == {"categories": ["学习", "工作"]}
    assert delta == 0  # refusals and the no-op wrote nothing
    assert listed == {"categories": ["学习", "工作"]}  # the definitions survive them all
    assert save_manifest({"refusal_errors": refusals, "delta": delta,
                          "categories": listed["categories"]}) == {
        "refusal_errors": refusals, "delta": 0, "categories": ["学习", "工作"]}


def test_meta_writes_never_touch_notes_outside_the_collect_directory(server, save_manifest):
    seed_count = commit_count(server)
    diary_before = (server.vault / DIARY_NOTE).read_bytes()
    manual_before = (server.vault / MANUAL_NOTE).read_bytes()
    root_before = (server.vault / "note.md").read_bytes()
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        entry = make_entry(http, "https://example.com/posts/scope")
        http.post(CATEGORIES, json={"name": "学习"})
        set_meta(http, entry["id"], category="学习", tags=["a", "b"])
        http.patch(CATEGORIES, json={"from": "学习", "to": "研究"})
        http.request("DELETE", CATEGORIES, json={"name": "研究"})
    diary_after = (server.vault / DIARY_NOTE).read_bytes()
    manual_after = (server.vault / MANUAL_NOTE).read_bytes()
    root_after = (server.vault / "note.md").read_bytes()
    touched = commits_since(server, seed_count)
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=server.vault, text=True, encoding="utf-8")
    assert diary_after == diary_before and manual_after == manual_before and root_after == root_before
    assert touched and all(path.startswith(f"{COLLECT_DIR}/") for path in touched), sorted(touched)
    assert status == ""  # every write was committed; nothing left dangling in the worktree
    assert save_manifest({"touched_paths": sorted(touched), "clean_status": status == ""}) == {
        "touched_paths": sorted(touched), "clean_status": True}


def test_concurrent_meta_and_category_operations_stay_consistent(server, save_manifest):
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        entry = make_entry(http, "https://example.com/posts/race")

        with ThreadPoolExecutor(max_workers=4) as pool:
            created = list(pool.map(lambda _: http.post(CATEGORIES, json={"name": "学习"}), range(4)))
        listed = http.get(CATEGORIES).json()["categories"]
        ok_creates = [response.status_code for response in created if response.status_code == 200]
        assert listed.count("学习") == 1  # concurrent same-name creates make exactly one
        assert len(ok_creates) == 1 and listed == ["学习"]

        with ThreadPoolExecutor(max_workers=3) as pool:
            raced = list(pool.map(
                lambda tags: set_meta(http, entry["id"], tags=tags),
                [["x"], ["y"], ["z"]]))
        codes = [response.status_code for response in raced]
        final = http.get(ENTRIES).json()["entries"]
        record = next(item for item in final if item["id"] == entry["id"])
        errors = [response.json().get("error") for response in raced if response.status_code != 200]
        props = frontmatter(server, f"{COLLECT_DIR}/{entry['id']}.md")
    assert all(code in (200, 400) for code in codes)
    assert all(error for error in errors)  # a loser refuses with a reason, never silence
    assert record["tags"] in (["x"], ["y"], ["z"])  # exactly one whole answer landed - no merge
    assert props["tags"] == record["tags"]  # the file agrees with the answer
    assert record["category"] is None
    assert save_manifest({
        "exactly_one_create": ok_creates == [200] and listed == ["学习"],
        "all_races_answered": all(code in (200, 400) for code in codes),
        "final_tags_whole": record["tags"] in (["x"], ["y"], ["z"]),
        "losers_refuse_with_reason": all(errors) if errors else True,
        "final_tags": record["tags"], "race_status": codes,
    }) == {
        "exactly_one_create": True, "all_races_answered": True, "final_tags_whole": True,
        "losers_refuse_with_reason": True, "final_tags": record["tags"], "race_status": codes,
    }
