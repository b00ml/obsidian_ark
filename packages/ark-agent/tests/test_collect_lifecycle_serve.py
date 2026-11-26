"""Collect issue 07 contracts over the real service: archive, discard and restore.

The lifecycle is one additive frontmatter key (`lifecycle: active|archived|discarded`,
`active` by default; entries written before the key existed read as active) and stays
orthogonal to the processing status: archiving or discarding keeps the entry, its source,
its processing outcome and the linked summary note, restoring never refetches or
resummarizes, and a repeat submission of an archived or discarded source locates the
original record without restoring, retrying or writing a second note. `GET /entries`
returns every lifecycle; the view split is the frontend's job.
"""

import hashlib
import json
import subprocess

import httpx
import pytest
import yaml
from ark_testkit import FakeUpstream, Response
from conftest import work_commits

ENTRIES = "/v1/plugins/collect/entries"
COLLECT_DIR = "Ark 工作区/collect"
NOTES_DIR = "收件箱/采集"

CANONICAL = "https://blog.example.com/blog/python-tips"
SHORT_LINK = "https://blog.example.com/blog/python-tips?utm_source=rss#top"
# The canonical identity names the entry id and the note file; the test computes it from
# the documented identity string itself, not from collect's code.
CANONICAL_HASH = hashlib.sha256(CANONICAL.encode("utf-8")).hexdigest()[:12]
NOTE_PATH = f"{NOTES_DIR}/Python tips-{CANONICAL_HASH}.md"
ENTRY_ID = f"c-{CANONICAL_HASH}"

SUMMARY = "虚拟环境把每个项目的依赖与系统解释器隔离开。"
POINTS = ["- **隔离** — 每个项目一个虚拟环境，依赖互不污染。",
          "- **创建** — 按项目单独创建，不装进系统解释器。"]
QUESTIONS = ["- 团队项目如何统一虚拟环境的工具链？", "- 容器与虚拟环境在依赖隔离上的边界在哪？"]
# Issue 09: the model answers {"summary", "note", "tags"} - the note is the template-filled
# body, and this fake one keeps the default 简要摘要 template's three-section shape.
NOTE_BODY = ("## 一句话摘要\n\n" + SUMMARY + "\n\n## 要点\n\n" + "\n".join(POINTS)
             + "\n\n## 值得追问的问题\n\n" + "\n".join(QUESTIONS))
MODEL_REPLY = json.dumps(
    {"summary": SUMMARY, "note": NOTE_BODY, "tags": ["python", "环境配置"]},
    ensure_ascii=False)

ARTICLE_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Python tips | Example Blog</title>
<meta property="og:title" content="Python tips">
<meta name="author" content="Alice Zhang">
<meta property="article:published_time" content="2024-03-10T09:30:00+08:00">
<link rel="canonical" href="https://blog.example.com/blog/python-tips">
</head><body><article>
<h1>Python tips</h1>
<p>Virtual environments keep every project's dependencies apart from the others. Create
one per project and never install packages into the system interpreter, so the global
site-packages stay clean and reproducible.</p>
</article></body></html>"""

CORE_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
    "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 100000\n"
)
ENV = "OPENAI_API_KEY=sk-test\n"


@pytest.fixture
def upstream():
    with FakeUpstream() as fake:
        fake.route("/blog/python-tips", Response.html(ARTICLE_HTML))
        yield fake


def start_collect(start_serve, fake_model, upstream, files=None):
    return start_serve(
        toml='extensions = ["ark-article"]\n[plugins]\nenabled = ["collect"]\n'
             + CORE_TOML.format(api_base=fake_model.api_base),
        env=ENV + f"ARK_ARTICLE_UPSTREAM={upstream.url}\n",
        files=files or {},
    )


def commit_count(server):
    """Work snapshots, not the schedule's own progress ticks (see `work_commits`)."""
    return work_commits(server.vault)


def deleted_paths(server):
    """Every path any commit in this vault's history ever deleted."""
    out = subprocess.check_output(
        ["git", "log", "--diff-filter=D", "--pretty=format:", "--name-only"],
        cwd=server.vault, text=True, encoding="utf-8")
    return {line for line in out.splitlines() if line.strip()}


def frontmatter(text):
    lines = text.splitlines()
    end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    return yaml.safe_load("\n".join(lines[1:end]))


def split_note(text):
    lines = text.splitlines()
    end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    return yaml.safe_load("\n".join(lines[1:end])), "\n".join(lines[end + 1:])


def entry_frontmatter(server, entry_id):
    return frontmatter((server.vault / COLLECT_DIR / f"{entry_id}.md").read_text(encoding="utf-8"))


def entry_stems(server):
    """The entry notes on disk, by the same rule the plugin lists them under.

    The plugin reserves `categories.md` (category definitions) and `scheduler.md` (catch-up
    progress) and skips both; a helper that globbed every `.md` would disagree with the very
    list it is being used to check. Kept here as one function so the other collect suites can
    share the same rule instead of restating it.
    """
    directory = server.vault / COLLECT_DIR
    if not directory.is_dir():
        return []
    reserved = {"categories.md", "scheduler.md"}
    return sorted(p.stem for p in directory.glob("*.md") if p.name not in reserved)


def notes(server):
    directory = server.vault / NOTES_DIR
    return sorted(p.name for p in directory.glob("*.md")) if directory.is_dir() else []


def patch_lifecycle(http, entry_id, action):
    return http.patch(ENTRIES, json={"id": entry_id, "action": action})


def test_archive_then_restore_moves_one_entry_without_touching_its_outcome(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        assert first["created"] is True and first["entry"]["status"] == "success"
        entry_id = first["entry"]["id"]
        before_archive = commit_count(server)
        notes_before = notes(server)

        archived = patch_lifecycle(http, entry_id, "archive")
        assert archived.status_code == 200
        record = archived.json()["entry"]
        archived_lifecycle = record["lifecycle"]
        archived_outcome = (record["status"], record["summary"], record["note_path"], record["error"])
        listed = http.get(ENTRIES).json()["entries"]
        props = entry_frontmatter(server, entry_id)
        commits_after_archive = commit_count(server)
    server.restart()
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        reloaded = http.get(ENTRIES).json()["entries"][0]
        restored = patch_lifecycle(http, entry_id, "restore")
        assert restored.status_code == 200
        back = restored.json()["entry"]
        final = http.get(ENTRIES).json()["entries"][0]
        notes_after = notes(server)
        model_calls = len(fake_model.requests)
        delta = commit_count(server) - before_archive
        files = entry_stems(server)
        gone = deleted_paths(server)
    assert archived_lifecycle == "archived"
    assert archived_outcome == ("success", SUMMARY, NOTE_PATH, None)  # outcome and note link untouched
    assert [item["id"] for item in listed] == [entry_id]  # GET returns every lifecycle; views split client-side
    assert [item["lifecycle"] for item in listed] == ["archived"]
    assert props["lifecycle"] == "archived"
    assert commits_after_archive - before_archive == 1  # the archive is exactly one snapshot
    assert reloaded["lifecycle"] == "archived"  # the state survives a reload
    assert reloaded["status"] == "success" and reloaded["summary"] == SUMMARY
    assert back["lifecycle"] == "active"
    assert (back["status"], back["summary"], back["note_path"], back["error"]) \
        == ("success", SUMMARY, NOTE_PATH, None)
    assert final["lifecycle"] == "active"
    assert notes_after == notes_before  # no note deleted, none recreated
    assert model_calls == 1  # restore never re-collects: no new model call
    assert files == [entry_id]
    assert delta == 2  # archive + restore, nothing else
    assert not gone  # nothing was ever deleted
    assert save_manifest({
        "archived_lifecycle": archived_lifecycle, "outcome_kept": list(archived_outcome),
        "listed_lifecycle": [item["lifecycle"] for item in listed],
        "file_lifecycle": props["lifecycle"], "archive_snapshot_delta": commits_after_archive - before_archive,
        "reloaded_lifecycle": reloaded["lifecycle"], "restored_lifecycle": back["lifecycle"],
        "restored_outcome": [back["status"], back["summary"], back["note_path"]],
        "note_files": notes_after, "model_calls": model_calls, "commit_delta": delta,
        "deleted_paths": sorted(gone),
    }) == {
        "archived_lifecycle": "archived", "outcome_kept": ["success", SUMMARY, NOTE_PATH, None],
        "listed_lifecycle": ["archived"], "file_lifecycle": "archived", "archive_snapshot_delta": 1,
        "reloaded_lifecycle": "archived", "restored_lifecycle": "active",
        "restored_outcome": ["success", SUMMARY, NOTE_PATH],
        "note_files": [NOTE_PATH.split("/", 2)[2]], "model_calls": 1, "commit_delta": 2,
        "deleted_paths": [],
    }


def test_discard_keeps_entry_and_note_and_a_repeat_locates_without_restoring(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        assert first["created"] is True and first["entry"]["status"] == "success"
        entry_id = first["entry"]["id"]
        before = commit_count(server)
        notes_before = notes(server)

        discarded = patch_lifecycle(http, entry_id, "discard")
        assert discarded.status_code == 200
        record = discarded.json()["entry"]
        discard_lifecycle = record["lifecycle"]
        discard_outcome = (record["status"], record["summary"], record["note_path"])

        # repeat submissions of the discarded source locate the original record as-is:
        # no restore, no retry, no second note - fast path (identity hit) and the
        # canonical re-check both answer the same record
        repeat_fast = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        repeat_canonical = http.post(ENTRIES, json={"url": f"{CANONICAL}?page=2"}).json()
        delta = commit_count(server) - before
        model_calls = len(fake_model.requests)
        note_props, _ = split_note((server.vault / NOTE_PATH).read_text(encoding="utf-8"))
        entry_props = entry_frontmatter(server, entry_id)
        listed = http.get(ENTRIES).json()["entries"]
        gone = deleted_paths(server)

        restored = patch_lifecycle(http, entry_id, "restore")
        assert restored.status_code == 200
        back = restored.json()["entry"]
        notes_after = notes(server)
    assert discard_lifecycle == "discarded"
    assert discard_outcome == ("success", SUMMARY, NOTE_PATH)  # outcome and note link untouched
    assert repeat_fast["created"] is False and repeat_canonical["created"] is False
    assert [result["entry"]["id"] for result in (repeat_fast, repeat_canonical)] == [entry_id, entry_id]
    assert all(result["entry"]["lifecycle"] == "discarded" for result in (repeat_fast, repeat_canonical))
    assert all(result["entry"]["summary"] == SUMMARY for result in (repeat_fast, repeat_canonical))
    assert delta == 1  # the discard alone; duplicates wrote nothing
    assert model_calls == 1  # duplicates never re-summarize
    assert note_props["source"] == CANONICAL  # the note body and props are exactly as collected
    assert entry_props["lifecycle"] == "discarded" and entry_props["status"] == "success"
    assert [item["lifecycle"] for item in listed] == ["discarded"]  # still listed, in its lifecycle
    assert not gone  # neither the entry nor the note was ever deleted
    assert notes_after == notes_before  # discard deletes no note
    assert back["lifecycle"] == "active" and back["summary"] == SUMMARY and back["note_path"] == NOTE_PATH
    assert save_manifest({
        "discard_lifecycle": discard_lifecycle, "outcome_kept": list(discard_outcome),
        "repeat_created_flags": [repeat_fast["created"], repeat_canonical["created"]],
        "repeat_located_original": [result["entry"]["id"] for result in (repeat_fast, repeat_canonical)],
        "repeat_still_discarded": [result["entry"]["lifecycle"] for result in (repeat_fast, repeat_canonical)],
        "commit_delta": delta, "model_calls": model_calls, "note_files": notes_after,
        "deleted_paths": sorted(gone), "restored_lifecycle": back["lifecycle"],
    }) == {
        "discard_lifecycle": "discarded", "outcome_kept": ["success", SUMMARY, NOTE_PATH],
        "repeat_created_flags": [False, False],
        "repeat_located_original": [entry_id, entry_id],
        "repeat_still_discarded": ["discarded", "discarded"],
        "commit_delta": 1, "model_calls": 1, "note_files": [NOTE_PATH.split("/", 2)[2]],
        "deleted_paths": [], "restored_lifecycle": "active",
    }


def test_duplicate_of_an_archived_source_locates_it_through_the_canonical_recheck(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        assert first["created"] is True
        entry_id = first["entry"]["id"]
        assert patch_lifecycle(http, entry_id, "archive").status_code == 200
        commits_after_archive = commit_count(server)

        # a link with its own distinct identity (page=2 stays) whose fetch resolves to
        # the canonical: the re-check finds the archived record and answers it as-is
        repeat = http.post(ENTRIES, json={"url": f"{CANONICAL}?page=2"}).json()
        delta = commit_count(server) - commits_after_archive
        model_calls = len(fake_model.requests)
        listed = http.get(ENTRIES).json()["entries"]
        upstream_hits = len(upstream.requests)
    assert repeat["created"] is False and repeat["entry"]["id"] == entry_id
    assert repeat["entry"]["lifecycle"] == "archived"  # located as-is, not restored
    assert repeat["entry"]["summary"] == SUMMARY  # no second summary run
    assert delta == 0  # the located duplicate wrote nothing
    assert model_calls == 1  # and never called the model again
    assert [item["id"] for item in listed] == [entry_id]
    assert entry_stems(server) == [entry_id]  # exactly one entry file, one note
    assert notes(server) == [NOTE_PATH.split("/", 2)[2]]
    assert upstream_hits >= 1  # the re-check fetch is how the canonical was resolved
    assert save_manifest({
        "located_archived_original": repeat["created"] is False and repeat["entry"]["id"] == entry_id,
        "still_archived": repeat["entry"]["lifecycle"],
        "commit_delta": delta, "model_calls": model_calls,
        "entry_files": entry_stems(server), "note_files": notes(server),
    }) == {
        "located_archived_original": True, "still_archived": "archived",
        "commit_delta": 0, "model_calls": 1,
        "entry_files": [ENTRY_ID], "note_files": [NOTE_PATH.split("/", 2)[2]],
    }


def test_lifecycle_refusals_leave_the_stored_state_alone(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        assert first["created"] is True
        entry_id = first["entry"]["id"]
        assert patch_lifecycle(http, entry_id, "archive").status_code == 200
        commits_before = commit_count(server)
        notes_before = notes(server)
        def refusal(entry_id_value, action):
            response = http.patch(ENTRIES, json={"id": entry_id_value, "action": action})
            return [response.status_code, response.json().get("error")]

        refusals = {
            "unknown_action": refusal(entry_id, "delete"),
            "null_action": http.patch(ENTRIES, json={"id": entry_id, "action": None}).json().get("error"),
            "missing_id": http.patch(ENTRIES, json={"action": "archive"}).json().get("error"),
            "unknown_id": refusal("c-doesnotexist0", "archive")[1],
            "blank_id": refusal("   ", "archive")[1],
            "nonobject": http.patch(ENTRIES, json=["a"]).json().get("error"),
            "not_json": http.patch(ENTRIES, content=b"not json",
                                   headers={"Content-Type": "application/json"}).json().get("error"),
        }
        bad_action_code = refusal(entry_id, "delete")[0]
        unknown_id_code = refusal("c-doesnotexist0", "archive")[0]
        delta = commit_count(server) - commits_before
        listed = http.get(ENTRIES).json()["entries"]
    assert refusals["unknown_action"] == [400, "action must be one of archive, discard, restore, retry"]
    assert refusals["null_action"] == "action must be one of archive, discard, restore, retry"
    assert refusals["missing_id"] == "id must be a collect entry ID"
    assert refusals["unknown_id"] == "no collect entry with id c-doesnotexist0"
    assert refusals["blank_id"] == "id must be a collect entry ID"
    assert refusals["nonobject"] == "request body must be a JSON object"
    assert refusals["not_json"] == "request body must be JSON"
    assert bad_action_code == 400 and unknown_id_code == 400
    assert delta == 0  # refusals leave no snapshots behind
    assert [item["lifecycle"] for item in listed] == ["archived"]  # the archived state survives them all
    assert listed[0]["status"] == "success" and listed[0]["summary"] == SUMMARY
    assert notes(server) == notes_before and entry_stems(server) == [entry_id]
    assert save_manifest({
        "refusal_errors": refusals, "commit_delta": delta,
        "state_after_refusals": [item["lifecycle"] for item in listed],
        "note_files": notes(server),
    }) == {
        "refusal_errors": refusals, "commit_delta": 0,
        "state_after_refusals": ["archived"], "note_files": [NOTE_PATH.split("/", 2)[2]],
    }


def test_a_lifecycle_request_already_in_the_target_state_writes_nothing(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        assert first["created"] is True
        entry_id = first["entry"]["id"]
        assert patch_lifecycle(http, entry_id, "archive").json()["entry"]["lifecycle"] == "archived"
        commits_after_archive = commit_count(server)
        repeat_archive = patch_lifecycle(http, entry_id, "archive")
        assert repeat_archive.status_code == 200
        repeat_archive_lifecycle = repeat_archive.json()["entry"]["lifecycle"]
        restored = patch_lifecycle(http, entry_id, "restore")
        assert restored.status_code == 200 and restored.json()["entry"]["lifecycle"] == "active"
        repeat_restore = patch_lifecycle(http, entry_id, "restore")
        assert repeat_restore.status_code == 200
        delta = commit_count(server) - commits_after_archive
    assert repeat_archive_lifecycle == "archived"  # the no-op still answers the record
    assert repeat_restore.json()["entry"]["lifecycle"] == "active"
    assert delta == 1  # only the real restore wrote a snapshot; the redundant calls wrote nothing
    assert save_manifest({"commit_delta": delta, "repeat_archive_lifecycle": repeat_archive_lifecycle}) == {
        "commit_delta": 1, "repeat_archive_lifecycle": "archived",
    }


def test_an_entry_without_the_lifecycle_key_reads_active_and_archives(start_serve, fake_model, upstream, save_manifest):
    # an issue-01/02 era note: no lifecycle key in the frontmatter at all
    legacy_url = "https://legacy.example.com/posts/old-article"
    legacy_id = "c-" + hashlib.sha256(legacy_url.encode("utf-8")).hexdigest()[:12]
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
    fake_model.content = MODEL_REPLY  # must never be reached
    server = start_collect(start_serve, fake_model, upstream, files={f"{COLLECT_DIR}/{legacy_id}.md": legacy_note})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        listed = http.get(ENTRIES).json()
        entry = listed["entries"][0]
        legacy_lifecycle, legacy_error = entry["lifecycle"], entry["error"]
        archived = patch_lifecycle(http, legacy_id, "archive")
        assert archived.status_code == 200
        props = entry_frontmatter(server, legacy_id)
        repeat = http.post(ENTRIES, json={"url": legacy_url}).json()
        stems = entry_stems(server)
        problems = listed["problems"]
        model_calls = len(fake_model.requests)
    assert legacy_lifecycle == "active"  # the missing key reads as active, not an error
    assert legacy_error == "页面需要登录才能查看，已拒绝返回内容"
    assert archived.json()["entry"]["lifecycle"] == "archived"
    assert props["lifecycle"] == "archived" and props["status"] == "failed"
    assert props["error"] == legacy_error and props["summary"] is None  # set_props kept the rest
    assert repeat["created"] is False and repeat["entry"]["id"] == legacy_id  # dedup finds the legacy record
    assert stems == [legacy_id] and problems == [] and model_calls == 0
    assert save_manifest({
        "legacy_reads_active": legacy_lifecycle, "legacy_error_kept": legacy_error,
        "archived_lifecycle": archived.json()["entry"]["lifecycle"], "file_lifecycle": props["lifecycle"],
        "repeat_created": repeat["created"], "files": stems, "problems": problems,
    }) == {
        "legacy_reads_active": "active", "legacy_error_kept": "页面需要登录才能查看，已拒绝返回内容",
        "archived_lifecycle": "archived", "file_lifecycle": "archived",
        "repeat_created": False, "files": [legacy_id], "problems": [],
    }
