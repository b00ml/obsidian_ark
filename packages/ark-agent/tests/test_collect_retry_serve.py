"""Collect issue 04 contracts over the real service: retry a failed or pending entry.

`PATCH /v1/plugins/collect/entries` with `{"id", "action": "retry"}` re-runs the source's
own pipeline on the same record - the entry file and its id never move. A retry that
learns the canonical identity adopts it (url/title, exactly as a fresh submission would
have filed them) unless another record already owns that source, which fails the retry
with the concrete reason instead of a second note. The processing status is the
concurrency gate: the retry claims it first with `set_props`, so a concurrent or
double-clicked retry reads `processing` and is refused with 400 before any work. The
response is terminal; a refused request writes nothing and the old reason stays.
"""

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
import yaml
from ark_testkit import FakeUpstream, Response
from virtual_clock import VirtualClock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ark-bili" / "tests"))
import fake_bilibili  # noqa: E402  the shared deterministic Bilibili upstream scenes

pytestmark = pytest.mark.usefixtures("collect_scheduler_tick")

ENTRIES = "/v1/plugins/collect/entries"
COLLECT_DIR = "Ark 工作区/collect"
NOTES_DIR = "收件箱/采集"

CANONICAL = "https://blog.example.com/blog/python-tips"
SHORT_LINK = "https://blog.example.com/blog/python-tips?utm_source=rss#top"
CANONICAL_HASH = hashlib.sha256(CANONICAL.encode("utf-8")).hexdigest()[:12]
NOTE_PATH = f"{NOTES_DIR}/Python tips-{CANONICAL_HASH}.md"

OTHER_CANONICAL = "https://blog.example.com/blog/other-post"
OTHER_HASH = hashlib.sha256(OTHER_CANONICAL.encode("utf-8")).hexdigest()[:12]
OTHER_NOTE_PATH = f"{NOTES_DIR}/Other post-{OTHER_HASH}.md"
OTHER_ID = f"c-{OTHER_HASH}"

SUMMARY = "虚拟环境把每个项目的依赖与系统解释器隔离开。"
POINTS = ["- **隔离** — 每个项目一个虚拟环境，依赖互不污染。",
          "- **创建** — 按项目单独创建，不装进系统解释器。"]
QUESTIONS = ["- 团队项目如何统一虚拟环境的工具链？"]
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
one per project and never install packages into the system interpreter.</p>
</article></body></html>"""

OTHER_HTML = ARTICLE_HTML.replace("python-tips", "other-post").replace("Python tips", "Other post")

PROCESSING_ENTRY = """---
id: c-processing00001
url: https://example.com/posts/in-flight
title: In-flight article
source: article
status: processing
created_at: 2026-11-22T09:00:00+08:00
summary: null
note_path: null
error: null
lifecycle: active
---
"""

CORE_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
    "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 100000\n"
)
ENV = "OPENAI_API_KEY=sk-test\n"


@pytest.fixture
def upstream():
    with FakeUpstream() as fake:
        fake_bilibili.install(fake)  # the bili scenes pick their scenario by BV number
        yield fake


def start_collect(start_serve, fake_model, upstream, files=None):
    extra = files or {}
    clock = None if any(path.endswith(".py") for path in extra) else VirtualClock()
    return start_serve(
        toml='extensions = ["ark-article"]\n[plugins]\nenabled = ["collect"]\n'
             + CORE_TOML.format(api_base=fake_model.api_base),
        env=ENV + f"ARK_ARTICLE_UPSTREAM={upstream.url}\n",
        files=extra,
        clock=clock,
    )


def commit_count(server):
    return int(subprocess.check_output(["git", "rev-list", "--count", "HEAD"], cwd=server.vault, text=True, encoding="utf-8"))


def frontmatter(text):
    lines = text.splitlines()
    end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    return yaml.safe_load("\n".join(lines[1:end]))


def entry_frontmatter(server, entry_id):
    return frontmatter((server.vault / COLLECT_DIR / f"{entry_id}.md").read_text(encoding="utf-8"))


def notes(server):
    directory = server.vault / NOTES_DIR
    return sorted(p.name for p in directory.glob("*.md")) if directory.is_dir() else []


def flaky_route(upstream, path, html, failures=1):
    """The page answers `failures` HTTP 403s first, then the real article: a transient
    upstream outage the retry is meant to outlive. Returns the request counter."""
    calls = {"n": 0}

    def page(request):
        calls["n"] += 1
        if calls["n"] <= failures:
            return Response(403, b"forbidden")
        return Response.html(html)

    upstream.route(path, page)
    return calls


def retry(http, entry_id):
    response = http.patch(ENTRIES, json={"id": entry_id, "action": "retry"})
    return response.status_code, response.json()


def test_retry_of_a_failed_submission_completes_on_the_same_record(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    calls = flaky_route(upstream, "/blog/python-tips", ARTICLE_HTML)
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        entry_id = first["entry"]["id"]
        assert first["created"] is True and first["entry"]["status"] == "failed"
        assert "HTTP 403" in first["entry"]["error"]
        original_path = first["entry"]["path"]
        before = commit_count(server)

        code, result = retry(http, entry_id)
        record = result["entry"]
        terminal = (record["status"], record["error"], record["summary"], record["note_path"])
        retry_url, retry_title = record["url"], record["title"]
        delta = commit_count(server) - before
        props = entry_frontmatter(server, entry_id)
        after_one = commit_count(server)

        code_again, again = retry(http, entry_id)
        delta_again = commit_count(server) - after_one
        listed = http.get(ENTRIES).json()["entries"]
        model_calls = len(fake_model.requests)
        fetches = calls["n"]
        note_files = notes(server)
    assert code == 200
    assert terminal == ("success", None, SUMMARY, NOTE_PATH)
    assert retry_url == CANONICAL  # the fetch's canonical link, as a fresh success would file
    assert retry_title == "Python tips"
    assert record["id"] == entry_id and record["path"] == original_path  # the record never moves
    assert record["transcribe_job"] is None  # the additive key rides every answer
    assert delta == 1  # the retry's claim and settle are one snapshot
    assert props["status"] == "success" and props["note_path"] == NOTE_PATH and props["error"] is None
    assert props["url"] == CANONICAL and props["title"] == "Python tips"
    assert code_again == 400 and "无需重试" in again["error"]  # a success is never retried
    assert delta_again == 0  # the refusal wrote nothing
    assert [item["id"] for item in listed] == [entry_id]
    assert note_files == [NOTE_PATH.split("/", 2)[2]]  # exactly one summary note
    assert fetches == 2 and model_calls == 1  # one re-fetch, one summarize - no duplicate work
    assert save_manifest({
        "status": terminal[0], "error": terminal[1], "summary": terminal[2], "note_path": terminal[3],
        "url_is_canonical": retry_url == CANONICAL, "same_id": record["id"] == entry_id,
        "commit_delta": delta, "second_retry_code": code_again, "second_retry_delta": delta_again,
        "entry_count": len(listed), "note_files": note_files,
        "fetches": fetches, "model_calls": model_calls,
    }) == {
        "status": "success", "error": None, "summary": SUMMARY, "note_path": NOTE_PATH,
        "url_is_canonical": True, "same_id": True,
        "commit_delta": 1, "second_retry_code": 400, "second_retry_delta": 0,
        "entry_count": 1, "note_files": [NOTE_PATH.split("/", 2)[2]],
        "fetches": 2, "model_calls": 1,
    }


def test_a_failed_retry_replaces_the_reason_and_the_entry_stays_retryable(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    flaky_route(upstream, "/blog/python-tips", ARTICLE_HTML)
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        entry_id = first["entry"]["id"]
        reason_before = first["entry"]["error"]
        before = commit_count(server)

        fake_model.status = 500  # the upstream healed, now the model breaks: a new reason
        code, result = retry(http, entry_id)
        failed_again = result["entry"]
        reason_after = failed_again["error"]
        delta = commit_count(server) - before
        props = entry_frontmatter(server, entry_id)
        notes_mid = notes(server)  # while the retry is still the only thing that ran

        fake_model.status = 200
        code_final, final = retry(http, entry_id)
        notes_after = notes(server)
        listed = http.get(ENTRIES).json()["entries"]
    assert code == 200
    assert failed_again["status"] == "failed" and failed_again["id"] == entry_id
    assert "摘要生成失败" in reason_after
    assert reason_after != reason_before  # the latest failure reason replaces the old one
    assert failed_again["url"] == CANONICAL  # the fetch succeeded, so the canonical is adopted
    assert failed_again["note_path"] is None and failed_again["summary"] is None
    assert props["error"] == reason_after and props["status"] == "failed"
    assert delta == 1
    assert notes_mid == []  # a failed retry leaves no stale note behind
    assert code_final == 200 and final["entry"]["status"] == "success"
    assert notes_after == [NOTE_PATH.split("/", 2)[2]]  # and a later retry completes on the same record
    assert [item["id"] for item in listed] == [entry_id]
    assert save_manifest({
        "reason_before": reason_before, "reason_after": reason_after,
        "reason_replaced": reason_after != reason_before, "still_failed": failed_again["status"],
        "url_adopted": failed_again["url"] == CANONICAL, "commit_delta": delta,
        "final_status": final["entry"]["status"], "note_files": notes_after,
    }) == {
        "reason_before": reason_before, "reason_after": reason_after,
        "reason_replaced": True, "still_failed": "failed",
        "url_adopted": True, "commit_delta": 1,
        "final_status": "success", "note_files": [NOTE_PATH.split("/", 2)[2]],
    }


def test_retry_refusals_leave_every_stored_state_alone(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    calls = flaky_route(upstream, "/blog/python-tips", ARTICLE_HTML)
    upstream.route("/blog/other-post", Response.html(OTHER_HTML))
    server = start_collect(start_serve, fake_model, upstream,
                           files={f"{COLLECT_DIR}/c-processing00001.md": PROCESSING_ENTRY})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        failed = http.post(ENTRIES, json={"url": SHORT_LINK}).json()["entry"]
        assert failed["status"] == "failed"
        success = http.post(ENTRIES, json={"url": OTHER_CANONICAL}).json()["entry"]
        assert success["status"] == "success"
        failed_id, success_id = failed["id"], success["id"]
        notes_before = notes(server)
        model_before = len(fake_model.requests)

        assert http.patch(ENTRIES, json={"id": failed_id, "action": "archive"}).status_code == 200
        archived_code, archived = retry(http, failed_id)
        assert http.patch(ENTRIES, json={"id": failed_id, "action": "restore"}).status_code == 200
        assert http.patch(ENTRIES, json={"id": failed_id, "action": "discard"}).status_code == 200
        discarded_code, discarded = retry(http, failed_id)
        assert http.patch(ENTRIES, json={"id": failed_id, "action": "restore"}).status_code == 200
        commits_before = commit_count(server)  # the refusals below are measured alone
        success_code, success_refusal = retry(http, success_id)
        processing_code, processing_refusal = retry(http, "c-processing00001")
        unknown_code, unknown = retry(http, "c-doesnotexist0")
        blank_code, blank = retry(http, "   ")
        delta = commit_count(server) - commits_before
        listed = {item["id"]: item["status"] for item in http.get(ENTRIES).json()["entries"]}
        notes_after = notes(server)
    assert archived_code == 400 and "恢复后才能重试" in archived["error"]
    assert discarded_code == 400 and "恢复后才能重试" in discarded["error"]
    assert success_code == 400 and "无需重试" in success_refusal["error"]
    assert processing_code == 400 and "正在处理中" in processing_refusal["error"]
    assert unknown_code == 400 and unknown["error"] == "no collect entry with id c-doesnotexist0"
    assert blank_code == 400 and blank["error"] == "id must be a collect entry ID"
    assert delta == 0  # refusals leave no snapshots behind
    assert listed == {failed_id: "failed", success_id: "success", "c-processing00001": "processing"}
    assert notes_after == notes_before and len(fake_model.requests) == model_before
    assert calls["n"] == 1  # only the first submission's fetch; the refusals never touched the extension
    assert save_manifest({
        "refusals": {"archived": archived_code, "discarded": discarded_code,
                     "success": success_code, "processing": processing_code,
                     "unknown": unknown_code, "blank": blank_code},
        "states_kept": listed, "commit_delta": delta,
        "note_files": notes_after, "model_calls": len(fake_model.requests),
    }) == {
        "refusals": {"archived": 400, "discarded": 400, "success": 400,
                     "processing": 400, "unknown": 400, "blank": 400},
        "states_kept": {failed_id: "failed", success_id: "success", "c-processing00001": "processing"},
        "commit_delta": 0, "note_files": [OTHER_NOTE_PATH.split("/", 2)[2]],
        "model_calls": model_before,
    }


def test_concurrent_retries_run_exactly_one_pipeline(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    calls = flaky_route(upstream, "/blog/python-tips", ARTICLE_HTML)
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        failed = http.post(ENTRIES, json={"url": SHORT_LINK}).json()["entry"]
        entry_id = failed["id"]
        assert failed["status"] == "failed"
        before = commit_count(server)

        def attempt(_):
            with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as client:
                return retry(client, entry_id)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(attempt, [None, None]))
        codes = sorted(code for code, _ in outcomes)
        delta = commit_count(server) - before
        listed = http.get(ENTRIES).json()["entries"]
        winner = next(result["entry"] for code, result in outcomes if code == 200)
    assert codes == [200, 400]  # exactly one retry ran; the other was refused
    assert "正在处理中" in next(result["error"] for code, result in outcomes if code == 400)
    assert winner["status"] == "success" and winner["id"] == entry_id
    assert winner["note_path"] == NOTE_PATH
    assert delta == 1  # the one pipeline's claim and settle
    assert [item["id"] for item in listed] == [entry_id] and listed[0]["status"] == "success"
    assert notes(server) == [NOTE_PATH.split("/", 2)[2]]  # one note, never two
    assert calls["n"] == 2 and len(fake_model.requests) == 1  # the loser never fetched or summarized
    assert save_manifest({
        "codes": codes, "winner_status": winner["status"], "commit_delta": delta,
        "note_files": notes(server), "fetches": calls["n"], "model_calls": len(fake_model.requests),
    }) == {
        "codes": [200, 400], "winner_status": "success", "commit_delta": 1,
        "note_files": [NOTE_PATH.split("/", 2)[2]], "fetches": 2, "model_calls": 1,
    }


def test_a_retry_clicked_while_one_is_in_flight_is_refused_as_processing(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    calls = flaky_route(upstream, "/blog/python-tips", ARTICLE_HTML)
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        failed = http.post(ENTRIES, json={"url": SHORT_LINK}).json()["entry"]
        entry_id = failed["id"]
        before = commit_count(server)
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(retry, http, entry_id)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:  # wait until the service confirms processing
                current = http.get(ENTRIES).json()["entries"][0]
                if current["id"] == entry_id and current["status"] == "processing":
                    break
                time.sleep(0.02)
            else:
                raise AssertionError("the first retry never claimed processing")
            seen_processing = current["status"]
            second_code, second = retry(http, entry_id)  # the double-click lands mid-flight
            first_code, first_result = first.result()
        delta = commit_count(server) - before
        listed = http.get(ENTRIES).json()["entries"]
    assert seen_processing == "processing"  # the service's confirmed in-flight state
    assert second_code == 400 and "正在处理中" in second["error"]
    assert first_code == 200 and first_result["entry"]["status"] == "success"
    assert first_result["entry"]["id"] == entry_id
    assert delta == 1  # only the first retry wrote
    assert notes(server) == [NOTE_PATH.split("/", 2)[2]] and calls["n"] == 2
    assert len(fake_model.requests) == 1
    assert [item["id"] for item in listed] == [entry_id] and listed[0]["status"] == "success"
    assert save_manifest({
        "processing_seen": seen_processing, "second_code": second_code, "first_code": first_code,
        "first_status": first_result["entry"]["status"], "commit_delta": delta,
        "note_files": notes(server), "model_calls": len(fake_model.requests),
    }) == {
        "processing_seen": "processing", "second_code": 400, "first_code": 200,
        "first_status": "success", "commit_delta": 1,
        "note_files": [NOTE_PATH.split("/", 2)[2]], "model_calls": 1,
    }


def test_a_retry_onto_an_existing_summary_note_refuses_before_writing_anything(start_serve, fake_model, upstream, save_manifest):
    """A retry whose summary note already exists is refused up front, not after a failed write.

    The plugin checks `_summary_exists` before it re-runs the pipeline, so the answer is a
    refusal that names the note and changes nothing: no note write, no second model call, and the
    record stays `failed` with the reason the user needs. Asserting the older "write then report"
    path would pin a sequence the code deliberately no longer follows - the check exists so a
    user's own note is never a target to overwrite in the first place.
    """
    fake_model.content = MODEL_REPLY
    flaky_route(upstream, "/blog/python-tips", ARTICLE_HTML)
    existing = "pre-existing note content, not collect's"
    server = start_collect(start_serve, fake_model, upstream, files={NOTE_PATH: existing})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        failed = http.post(ENTRIES, json={"url": SHORT_LINK, "title": "Python tips"}).json()["entry"]
        entry_id = failed["id"]
        assert failed["status"] == "failed"
        calls_before = len(fake_model.requests)
        code, result = retry(http, entry_id)
        listed = http.get(ENTRIES).json()["entries"]
    assert code == 400
    assert "摘要笔记已存在" in result["error"]  # names the reason, not a path
    assert len(fake_model.requests) == calls_before  # refused before re-running the pipeline
    assert (server.vault / NOTE_PATH).read_text(encoding="utf-8") == existing  # never overwritten
    assert [item["id"] for item in listed] == [entry_id] and listed[0]["status"] == "failed"
    assert save_manifest({
        "refused": code == 400,
        "names_the_reason": "摘要笔记已存在" in result["error"],
        "no_new_model_call": len(fake_model.requests) == calls_before,
        "preexisting_kept": (server.vault / NOTE_PATH).read_text(encoding="utf-8") == existing,
    }) == {
        "refused": True,
        "names_the_reason": True,
        "no_new_model_call": True,
        "preexisting_kept": True,
    }


# --- issue 04, bili side: the pending wait and its recorded transcription job ---

BILI_URL = f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"
BILI_IDENTITY = f"bili:{fake_bilibili.BV_NONE}:p1"
BILI_HASH = hashlib.sha256(BILI_IDENTITY.encode("utf-8")).hexdigest()[:12]
BILI_ENTRY_ID = f"c-{BILI_HASH}"
BILI_NOTE_PATH = f"{NOTES_DIR}/{fake_bilibili.TITLE}-{BILI_HASH}.md"

STUB_MODULE = "collect_retry_transcriber"


def stub_source(kind, gate=None):
    """The transcription stand-in the ark-bili extension loads: `instant` finishes at
    once, `gated` waits for the gate file the test opens, `failing` always fails."""
    if kind == "instant":
        return ("def transcribe(request, progress):\n"
                "    progress('转写中', 0.5)\n"
                "    return [{'from': 1.0, 'content': '替身转写的文本'}]\n")
    if kind == "gated":
        return ("import time\n"
                "from pathlib import Path\n"
                f"GATE = Path(r'{gate.as_posix()}')\n"
                "def transcribe(request, progress):\n"
                "    progress('转写中', 0.5)\n"
                "    while not GATE.exists():\n"
                "        time.sleep(0.05)\n"
                "    return [{'from': 1.0, 'content': '替身转写的文本'}]\n")
    return ("def transcribe(request, progress):\n"
            "    raise RuntimeError('替身转写失败')\n")


def start_bili_collect(start_serve, fake_model, upstream, *, stub=None, gate=None, files=None):
    env = f"ARK_BILI_UPSTREAM={upstream.url}\n"
    extra = dict(files or {})
    if stub is not None:
        extra[f"{STUB_MODULE}.py"] = stub_source(stub, gate=gate)
        env += f"ARK_BILI_TRANSCRIBER={STUB_MODULE}:transcribe\n"
    clock = None if any(path.endswith(".py") for path in extra) else VirtualClock()
    return start_serve(
        toml='extensions = ["ark-bili"]\n[plugins]\nenabled = ["collect"]\n'
             + CORE_TOML.format(api_base=fake_model.api_base),
        env=env, files=extra, clock=clock,
    )


def pending_job(entry):
    """The job id a pending entry waits on: the response's own additive key."""
    return entry["transcribe_job"]


def retry_until_terminal(http, entry_id, *, deadline_seconds=15):
    """Retry a pending entry until its recorded job finishes and the pipeline lands.

    The stand-in polls the gate every 50ms, so the first retry can still see the job as
    running - which is a zero-write `transcribing` answer, safe to simply repeat."""
    deadline = time.monotonic() + deadline_seconds
    while True:
        code, result = retry(http, entry_id)
        record = result["entry"]
        if record["status"] != "pending":
            return code, result, record
        if time.monotonic() > deadline:
            raise AssertionError(f"the retry never left pending: {result}")
        time.sleep(0.2)


def test_bili_pending_retry_after_transcription_completes_links_one_note(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_bili_collect(start_serve, fake_model, upstream, stub="instant")
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": BILI_URL}).json()
        entry = first["entry"]
        entry_id = entry["id"]
        assert first["created"] is True and entry["status"] == "pending"
        job = pending_job(entry)
        assert job and "本地转写已启动（任务 " in entry["error"]
        props_before = entry_frontmatter(server, entry_id)
        before = commit_count(server)

        code, result = retry(http, entry_id)
        record = result["entry"]
        delta = commit_count(server) - before
        props = entry_frontmatter(server, entry_id)
        listed = http.get(ENTRIES).json()["entries"]
        model_calls = len(fake_model.requests)
    assert code == 200
    assert record["status"] == "success" and record["id"] == entry_id
    assert record["summary"] == SUMMARY and record["note_path"] == BILI_NOTE_PATH
    assert record["error"] is None and record["url"] == BILI_URL  # the stored canonical link
    assert (server.vault / BILI_NOTE_PATH).is_file()
    assert props_before["transcribe_job"] == job  # issue 03's pending claim records the key
    assert props["status"] == "success" and props["transcribe_job"] == job  # the spent job stays as provenance
    assert delta == 1
    assert [item["id"] for item in listed] == [entry_id]
    assert notes(server) == [BILI_NOTE_PATH.split("/", 2)[2]]
    assert model_calls == 1  # the finished transcription went straight into one summary
    assert save_manifest({
        "pending_job_recorded": bool(job), "status": record["status"], "same_id": record["id"] == entry_id,
        "note_path": record["note_path"], "job_kept_as_provenance": props["transcribe_job"] == job,
        "commit_delta": delta, "note_files": notes(server), "model_calls": model_calls,
    }) == {
        "pending_job_recorded": True, "status": "success", "same_id": True,
        "note_path": BILI_NOTE_PATH, "job_kept_as_provenance": True,
        "commit_delta": 1, "note_files": [BILI_NOTE_PATH.split("/", 2)[2]], "model_calls": 1,
    }


def test_bili_pending_retry_while_transcription_runs_writes_nothing(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached: the transcription is not done
    # the gate path must exist before the vault files are written, so the stub can bake it in
    with tempfile.TemporaryDirectory() as tmp:
        gate = Path(tmp) / "gate"
        server = start_bili_collect(start_serve, fake_model, upstream, stub="gated", gate=gate)
        with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
            first = http.post(ENTRIES, json={"url": BILI_URL}).json()
            entry_id = first["entry"]["id"]
            assert first["entry"]["status"] == "pending"
            stored = entry_frontmatter(server, entry_id)
            before = commit_count(server)

            code, result = retry(http, entry_id)
            record = result["entry"]
            delta = commit_count(server) - before
            after = entry_frontmatter(server, entry_id)
            listed = http.get(ENTRIES).json()["entries"]

            gate.write_text("open", encoding="utf-8")  # the stand-in finishes at last
            code_final, final, terminal = retry_until_terminal(http, entry_id)
            delta_final = commit_count(server) - delta - before
            notes_after = notes(server)
            model_calls = len(fake_model.requests)
    assert code == 200
    assert result.get("transcribing") is True  # the answer says the wait goes on
    assert record["status"] == "pending" and record["id"] == entry_id
    assert record["error"] == first["entry"]["error"]  # the stored message, unchanged
    assert delta == 0 and after == stored  # zero writes, no meaningless snapshot
    assert [item["id"] for item in listed] == [entry_id] and listed[0]["status"] == "pending"
    assert code_final == 200 and terminal["status"] == "success"
    assert terminal["note_path"] == BILI_NOTE_PATH
    assert delta_final == 1  # only the completing retry wrote
    assert notes_after == [BILI_NOTE_PATH.split("/", 2)[2]]
    assert model_calls == 1
    assert save_manifest({
        "transcribing_flag": result.get("transcribing"), "status_kept": record["status"],
        "zero_writes": delta == 0 and after == stored,
        "final_status": terminal["status"], "commit_delta_of_completion": delta_final,
        "note_files": notes_after, "model_calls": model_calls,
    }) == {
        "transcribing_flag": True, "status_kept": "pending", "zero_writes": True,
        "final_status": "success", "commit_delta_of_completion": 1,
        "note_files": [BILI_NOTE_PATH.split("/", 2)[2]], "model_calls": 1,
    }


def test_bili_pending_retry_after_a_failed_job_restarts_and_stays_pending(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached: there is never any text
    server = start_bili_collect(start_serve, fake_model, upstream, stub="failing")
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": BILI_URL}).json()
        entry_id = first["entry"]["id"]
        assert first["entry"]["status"] == "pending"
        job_before = pending_job(first["entry"])
        before = commit_count(server)

        code, result = retry(http, entry_id)
        record = result["entry"]
        job_after = pending_job(record)
        delta = commit_count(server) - before
        props = entry_frontmatter(server, entry_id)
        listed = http.get(ENTRIES).json()["entries"]
    assert code == 200
    assert record["status"] == "pending" and record["id"] == entry_id
    assert job_after and job_after != job_before  # a fresh job owns the wait now
    assert "上次转写未完成" in record["error"] and "替身转写失败" in record["error"]
    assert f"任务 {job_after}" in record["error"] and "完成后自动生成摘要" in record["error"]
    assert props["status"] == "pending" and props["transcribe_job"] == job_after
    assert delta == 1
    assert [item["id"] for item in listed] == [entry_id]
    assert notes(server) == [] and len(fake_model.requests) == 0  # no text, no summary, no note
    assert save_manifest({
        "status": record["status"], "job_restarted": job_after != job_before,
        "error": record["error"], "commit_delta": delta,
        "note_files": notes(server), "model_calls": len(fake_model.requests),
    }) == {
        "status": "pending", "job_restarted": True,
        "error": record["error"], "commit_delta": 1,
        "note_files": [], "model_calls": 0,
    }


def test_bili_pending_retry_after_extension_restart_restarts_the_lost_job(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    with tempfile.TemporaryDirectory() as tmp:
        gate = Path(tmp) / "gate"  # never opened: the first job never finishes
        server = start_bili_collect(start_serve, fake_model, upstream, stub="gated", gate=gate)
        with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
            first = http.post(ENTRIES, json={"url": BILI_URL}).json()
            entry_id = first["entry"]["id"]
            job_before = pending_job(first["entry"])
            assert first["entry"]["status"] == "pending"

            server.restart()  # the extension's in-memory jobs die with the old process
            code, result = retry(http, entry_id)
            record = result["entry"]
            job_after = pending_job(record)

            gate.write_text("open", encoding="utf-8")
            code_final, final, terminal = retry_until_terminal(http, entry_id)
            notes_after = notes(server)
    assert code == 200
    assert record["status"] == "pending"
    assert job_after and job_after != job_before  # the lost job was replaced, not reused
    assert "已重新启动（任务 " in record["error"]
    assert code_final == 200 and terminal["status"] == "success"  # and the new job completes
    assert terminal["note_path"] == BILI_NOTE_PATH
    assert notes_after == [BILI_NOTE_PATH.split("/", 2)[2]]
    assert save_manifest({
        "status": record["status"], "job_replaced": job_after != job_before,
        "final_status": terminal["status"], "note_files": notes_after,
    }) == {
        "status": "pending", "job_replaced": True,
        "final_status": "success", "note_files": [BILI_NOTE_PATH.split("/", 2)[2]],
    }


@pytest.mark.skipif(
    importlib.util.find_spec("yt_dlp") is not None and importlib.util.find_spec("faster_whisper") is not None,
    reason="the optional transcribe extra is installed here, so bili_transcribe_start would not fail")
def test_bili_failed_retry_without_transcription_still_fails_with_the_reason(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached
    server = start_bili_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": BILI_URL}).json()
        entry_id = first["entry"]["id"]
        assert first["entry"]["status"] == "failed"
        before = commit_count(server)
        code, result = retry(http, entry_id)
        record = result["entry"]
        delta = commit_count(server) - before
        listed = http.get(ENTRIES).json()["entries"]
    assert code == 200
    assert record["status"] == "failed" and record["id"] == entry_id
    assert "没有可用字幕" in record["error"]  # the fresh reason, same deterministic upstream
    assert record["note_path"] is None and record["summary"] is None
    assert delta == 1
    assert [item["id"] for item in listed] == [entry_id]
    assert notes(server) == [] and len(fake_model.requests) == 0
    assert save_manifest({
        "status": record["status"], "same_id": record["id"] == entry_id,
        "reason_kept": "没有可用字幕" in record["error"],
        "note_files": notes(server), "model_calls": len(fake_model.requests),
    }) == {
        "status": "failed", "same_id": True, "reason_kept": True,
        "note_files": [], "model_calls": 0,
    }


def test_bili_part_out_of_range_retry_stays_failed_on_the_requested_part(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached: the part does not exist
    server = start_bili_collect(start_serve, fake_model, upstream)
    url = f"https://www.bilibili.com/video/{fake_bilibili.BV_CC}?p=5"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": url}).json()
        entry_id = first["entry"]["id"]
        assert first["entry"]["status"] == "failed"
        code, result = retry(http, entry_id)
        record = result["entry"]
        listed = http.get(ENTRIES).json()["entries"]
    assert code == 200
    assert record["status"] == "failed" and record["id"] == entry_id
    assert "分 P 不存在" in record["error"] and "第 5 个" in record["error"]
    assert record["url"] == url  # the requested part stays on the record
    assert record["note_path"] is None and record["summary"] is None
    assert [item["id"] for item in listed] == [entry_id]
    assert notes(server) == [] and len(fake_model.requests) == 0
    assert save_manifest({
        "status": record["status"], "url_kept": record["url"] == url,
        "note_files": notes(server), "model_calls": len(fake_model.requests),
    }) == {"status": "failed", "url_kept": True, "note_files": [], "model_calls": 0}
