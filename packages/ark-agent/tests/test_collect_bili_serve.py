"""Collect issue 03 contracts over the real service: Bilibili videos go through the
same pipeline, one identity per BV number and part.

One synchronous POST takes a bili link through the `ark-bili` extension (`bili_meta`,
`bili_transcript`, optionally `bili_transcribe_start`, upstream faked), one budget-managed
model call and the Core `write` boundary into one video summary note under `收件箱/采集/`.
The identity is `bili:<BV号>:p<N>` with an unspecified part meaning part one, so `p=2`
is a second record and a second note. No usable text keeps the entry: a started local
transcription leaves it `pending` with the job id, everything else `failed` with the
concrete reason - never a fabricated summary.
"""

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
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
STATUS = "/v1/plugins/collect/transcribe-status"
COLLECT_DIR = "Ark 工作区/collect"
NOTES_DIR = "收件箱/采集"

TITLE = fake_bilibili.TITLE
AUTHOR = "测试UP"
PUBLISHED = "2024-05-01"  # the date part of the fake video's pubdate, as the note records it
CANONICAL = f"https://www.bilibili.com/video/{fake_bilibili.BV_CC}"

SUMMARY = "这是一个 Python 入门视频，讲解安装与基本用法。"
POINTS = ["- **安装** — [0:01] 先安装解释器。", "- **上手** — 演示了第一段程序。"]
QUESTIONS = ["- 接下来应该学哪个主题？"]
# Issue 09: the model answers {"summary", "note", "tags"} - the note is the template-filled
# body, and this fake one keeps the default 简要摘要 template's three-section shape.
NOTE_BODY = ("## 一句话摘要\n\n" + SUMMARY + "\n\n## 要点\n\n" + "\n".join(POINTS)
             + "\n\n## 值得追问的问题\n\n" + "\n".join(QUESTIONS))
MODEL_REPLY = json.dumps(
    {"summary": SUMMARY, "note": NOTE_BODY, "tags": ["python", "入门"]},
    ensure_ascii=False)

# The documented identity string names the entry id and the note file; the test computes
# it from the identity format itself, not from collect's code.
def identity_of(bvid, page=1):
    return f"bili:{bvid}:p{page}"


def hash12(identity):
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]


CORE_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
    "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 100000\n"
)
ENV = "OPENAI_API_KEY=sk-test\n"

# A stand-in transcriber the extension loads via ARK_BILI_TRANSCRIBER: the host passes
# only ARK_BILI_* variables to the extension subprocess, so the module is placed in the
# vault - the extension's working directory - instead of relying on PYTHONPATH.
TRANSCRIBER = "collect_transcriber_stub:transcribe"
TRANSCRIBER_STUB = '''"""Collect test stand-in: a transcription that finishes at once with fixed text."""


def transcribe(request, progress):
    progress("转写中", 0.5)
    return [{"from": 1.0, "content": "替身转写的文本"}]
'''


@pytest.fixture
def upstream():
    with FakeUpstream() as fake:
        fake_bilibili.install(fake)
        yield fake


def start_collect(start_serve, fake_model, upstream, *, transcriber=None, files=None, stub=None):
    env = ENV + f"ARK_BILI_UPSTREAM={upstream.url}\n"
    extra = dict(files or {})
    if stub is not None:
        # a named stand-in the test shapes itself (gated, failing...): (module, source)
        name, source = stub
        extra[f"{name}.py"] = source
        env += f"ARK_BILI_TRANSCRIBER={name}:transcribe\n"
    elif transcriber is not None:
        extra["collect_transcriber_stub.py"] = TRANSCRIBER_STUB
        env += f"ARK_BILI_TRANSCRIBER={transcriber}\n"
    # Stand-in modules are real subprocess fixtures and receive the sitecustomize clock;
    # all other cases use the same in-process ServerRuntime with the injected controller.
    clock = None if any(path.endswith(".py") for path in extra) else VirtualClock()
    server = start_serve(
        toml='extensions = ["ark-bili"]\n[plugins]\nenabled = ["collect"]\n'
             + CORE_TOML.format(api_base=fake_model.api_base),
        env=env,
        files=extra,
        clock=clock,
    )
    wait_for_scheduler_anchor(server)
    return server


def wait_for_scheduler_anchor(server):
    # The file can be visible before its startup snapshot lands in Git.
    note = f"HEAD:{COLLECT_DIR}/scheduler.md"
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if subprocess.run(["git", "cat-file", "-e", note], cwd=server.vault, capture_output=True).returncode == 0:
            return
        time.sleep(0.05)
    raise AssertionError("Collect scheduler did not commit its startup cursor")


def commit_count(server):
    return int(subprocess.check_output(["git", "rev-list", "--count", "HEAD"], cwd=server.vault, text=True, encoding="utf-8"))


def split_note(text):
    lines = text.splitlines()
    end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    return yaml.safe_load("\n".join(lines[1:end])), "\n".join(lines[end + 1:])


def notes(server):
    directory = server.vault / NOTES_DIR
    return sorted(p.name for p in directory.glob("*.md")) if directory.is_dir() else []


def test_submit_collects_a_video_subtitle_into_one_linked_note(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    identity = identity_of(fake_bilibili.BV_CC)
    entry_id, file_hash = f"c-{hash12(identity)}", hash12(identity)
    note_path = f"{NOTES_DIR}/{TITLE}-{file_hash}.md"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        before = commit_count(server)
        response = http.post(ENTRIES, json={"url": CANONICAL})
        assert response.status_code == 200
        result = response.json()
        entry = result["entry"]
        created = result["created"] is True
        terminal = (entry["status"], entry["error"], entry["summary"])
        entry_url, entry_title, entry_source = entry["url"], entry["title"], entry["source"]
        note_path_answer, entry_path = entry["note_path"], entry["path"]
        delta = commit_count(server) - before
        note_text = (server.vault / note_path).read_text(encoding="utf-8")
        props, body = split_note(note_text)
        entry_props, entry_body = split_note((server.vault / entry_path).read_text(encoding="utf-8"))
        listed = http.get(ENTRIES).json()["entries"]
    assert created
    assert terminal == ("success", None, SUMMARY)
    assert entry_url == CANONICAL  # meta's canonical link, no part on part one
    assert entry_title == TITLE and entry_source == "bili"
    assert note_path_answer == note_path
    assert entry_path == f"{COLLECT_DIR}/{entry_id}.md" and delta == 1
    assert props["source"] == CANONICAL and props["type"] == "video"
    assert props["author"] == AUTHOR and props["published"] == PUBLISHED
    assert props["tags"] == ["python", "入门"]
    assert "## 一句话摘要" in body and SUMMARY in body and "## 要点" in body and "## 值得追问的问题" in body
    assert entry_props["status"] == "success" and entry_props["note_path"] == note_path
    assert entry_props["summary"] == SUMMARY and entry_props["error"] is None
    assert entry_body.strip() == ""  # the entry stays frontmatter-only; the summary lives in the note
    assert [item["id"] for item in listed] == [entry_id] and listed[0]["note_path"] == note_path
    assert notes(server) == [note_path.split("/", 2)[2]]
    assert len(fake_model.requests) == 1  # exactly one model call for the whole submission
    assert save_manifest({
        "created": created, "status": terminal[0], "error": terminal[1], "summary": terminal[2],
        "url_is_canonical": entry_url == CANONICAL, "title": entry_title, "source": entry_source,
        "note_path": note_path_answer, "entry_id": entry_id, "commit_delta": delta,
        "note_source": props["source"], "note_type": props["type"], "note_published": props["published"],
        "model_calls": len(fake_model.requests), "note_files": notes(server),
    }) == {
        "created": True, "status": "success", "error": None, "summary": SUMMARY,
        "url_is_canonical": True, "title": TITLE, "source": "bili",
        "note_path": note_path, "entry_id": entry_id, "commit_delta": 1,
        "note_source": CANONICAL, "note_type": "video", "note_published": PUBLISHED,
        "model_calls": 1, "note_files": [note_path.split("/", 2)[2]],
    }


def test_no_part_p1_and_tracking_are_one_source_and_p2_is_another(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    bvid = fake_bilibili.BV_MULTI
    first_id, first_hash = f"c-{hash12(identity_of(bvid))}", hash12(identity_of(bvid))
    second_id, second_hash = f"c-{hash12(identity_of(bvid, 2))}", hash12(identity_of(bvid, 2))
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        bare = http.post(ENTRIES, json={"url": f"https://www.bilibili.com/video/{bvid}"}).json()
        assert bare["created"] is True and bare["entry"]["status"] == "success"
        after_first = commit_count(server)
        via_p1 = http.post(ENTRIES, json={"url": f"https://www.bilibili.com/video/{bvid}?p=1"}).json()
        via_p1_tracking = http.post(
            ENTRIES, json={"url": f"https://www.bilibili.com/video/{bvid}?p=1&utm_source=feed#top"}).json()
        located = [result["created"] is False and result["entry"]["id"] == first_id
                   for result in (via_p1, via_p1_tracking)]
        delta_of_duplicates = commit_count(server) - after_first
        second = http.post(ENTRIES, json={"url": f"https://www.bilibili.com/video/{bvid}?p=2"}).json()
        second_entry = second["entry"]
        delta_of_second = commit_count(server) - after_first - delta_of_duplicates
        listed = http.get(ENTRIES).json()["entries"]
    assert all(located)
    assert delta_of_duplicates == 0  # located submissions write nothing and call the model never again
    assert second["created"] is True and second_entry["status"] == "success"
    assert second_entry["id"] == second_id and second_entry["path"] == f"{COLLECT_DIR}/{second_id}.md"
    assert second_entry["url"] == f"https://www.bilibili.com/video/{bvid}?p=2"  # the part stays on the link
    assert delta_of_second == 1  # the second part is its own record and its own snapshot
    assert second_entry["note_path"] == f"{NOTES_DIR}/{TITLE}-{second_hash}.md"
    assert sorted(item["id"] for item in listed) == sorted([first_id, second_id])
    assert notes(server) == sorted([f"{TITLE}-{first_hash}.md", f"{TITLE}-{second_hash}.md"])
    assert len(fake_model.requests) == 2  # one call per collected part, none for the repeats
    assert save_manifest({
        "located_same_id": located, "commit_delta_of_duplicates": delta_of_duplicates,
        "second_created": second["created"] is True, "second_id": second_id,
        "second_url": second_entry["url"], "second_note": second_entry["note_path"],
        "entry_count": len(listed), "model_calls": len(fake_model.requests),
        "note_files": notes(server),
    }) == {
        "located_same_id": [True, True], "commit_delta_of_duplicates": 0,
        "second_created": True, "second_id": second_id,
        "second_url": f"https://www.bilibili.com/video/{bvid}?p=2",
        "second_note": f"{NOTES_DIR}/{TITLE}-{second_hash}.md",
        "entry_count": 2, "model_calls": 2,
        "note_files": sorted([f"{TITLE}-{first_hash}.md", f"{TITLE}-{second_hash}.md"]),
    }


def test_short_link_lands_on_the_resolved_bv_identity(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    upstream.route("/short", Response.redirect(f"{upstream.url}/video/{fake_bilibili.BV_CC}"))
    upstream.route(f"/video/{fake_bilibili.BV_CC}",
                   Response.html(f'<html><body><a href="/video/{fake_bilibili.BV_CC}">'
                                 f'{fake_bilibili.BV_CC}</a></body></html>'))
    server = start_collect(start_serve, fake_model, upstream)
    identity = identity_of(fake_bilibili.BV_CC)
    entry_id = f"c-{hash12(identity)}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        via_short = http.post(ENTRIES, json={"url": "https://b23.tv/short"}).json()
        assert via_short["created"] is True and via_short["entry"]["status"] == "success"
        after_first = commit_count(server)
        via_canonical = http.post(ENTRIES, json={"url": CANONICAL}).json()
        listed = http.get(ENTRIES).json()["entries"]
        delta = commit_count(server) - after_first
    short_entry = via_short["entry"]
    assert short_entry["id"] == entry_id  # the resolved BV and part one are the identity
    assert short_entry["url"] == CANONICAL  # the canonical link, not the short link
    assert via_canonical["created"] is False and via_canonical["entry"]["id"] == entry_id
    assert len(listed) == 1 and delta == 0 and len(fake_model.requests) == 1
    assert save_manifest({
        "short_entry_id": entry_id, "url_is_canonical": short_entry["url"] == CANONICAL,
        "canonical_located": via_canonical["created"] is False, "entry_count": len(listed),
        "commit_delta_of_duplicate": delta, "model_calls": len(fake_model.requests),
    }) == {
        "short_entry_id": entry_id, "url_is_canonical": True,
        "canonical_located": True, "entry_count": 1,
        "commit_delta_of_duplicate": 0, "model_calls": 1,
    }


@pytest.mark.skipif(
    importlib.util.find_spec("yt_dlp") is not None and importlib.util.find_spec("faster_whisper") is not None,
    reason="the optional transcribe extra is installed here, so bili_transcribe_start would not fail")
def test_no_subtitle_and_unusable_transcription_keep_a_failed_entry(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached: there is no text to summarize
    server = start_collect(start_serve, fake_model, upstream)
    identity = identity_of(fake_bilibili.BV_NONE)
    entry_id = f"c-{hash12(identity)}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = http.post(ENTRIES, json={"url": f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"}).json()
        entry = result["entry"]
        repeat = http.post(ENTRIES, json={"url": f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"}).json()
        listed = http.get(ENTRIES).json()["entries"]
    assert result["created"] is True
    assert entry["status"] == "failed" and entry["id"] == entry_id
    assert "该视频没有字幕" in entry["error"] and "本地转写不可用" in entry["error"]
    assert entry["note_path"] is None and entry["summary"] is None
    assert entry["url"] == f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"  # meta answered, so canonical
    assert repeat["created"] is False and repeat["entry"]["id"] == entry_id
    assert [item["id"] for item in listed] == [entry_id]
    assert notes(server) == [] and len(fake_model.requests) == 0  # no note, no fake summary, no model call
    assert save_manifest({
        "status": entry["status"], "error": entry["error"], "entry_id": entry_id,
        "repeat_located": repeat["created"] is False, "note_files": notes(server),
        "model_calls": len(fake_model.requests),
    }) == {
        "status": "failed", "error": entry["error"], "entry_id": entry_id,
        "repeat_located": True, "note_files": [], "model_calls": 0,
    }


@pytest.mark.skipif(
    importlib.util.find_spec("yt_dlp") is not None and importlib.util.find_spec("faster_whisper") is not None,
    reason="the optional transcribe extra is installed here, so bili_transcribe_start would not fail")
def test_no_subtitle_reports_why_the_transcription_cannot_start(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        entry = http.post(
            ENTRIES, json={"url": f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"}).json()["entry"]
    assert entry["status"] == "failed"
    assert "该视频没有字幕" in entry["error"] and "未安装可选依赖" in entry["error"]
    assert save_manifest({"status": entry["status"], "error": entry["error"]}) == {
        "status": "failed", "error": entry["error"]}


def test_meta_failure_keeps_a_failed_entry_and_locates_on_resubmission(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached
    server = start_collect(start_serve, fake_model, upstream)
    identity = identity_of(fake_bilibili.BV_GONE)
    entry_id = f"c-{hash12(identity)}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = http.post(ENTRIES, json={"url": f"https://www.bilibili.com/video/{fake_bilibili.BV_GONE}"}).json()
        entry = result["entry"]
        repeat = http.post(ENTRIES, json={"url": f"https://www.bilibili.com/video/{fake_bilibili.BV_GONE}"}).json()
    assert result["created"] is True
    assert entry["status"] == "failed" and entry["id"] == entry_id
    assert "BV1gone00001" in entry["error"]  # the extension's own reason, with the BV in it
    assert entry["note_path"] is None and entry["summary"] is None
    assert entry["url"] == f"https://www.bilibili.com/video/{fake_bilibili.BV_GONE}"  # verbatim: nothing learned
    assert repeat["created"] is False and repeat["entry"]["id"] == entry_id  # zero further extension calls
    assert notes(server) == [] and len(fake_model.requests) == 0
    assert save_manifest({
        "status": entry["status"], "error": entry["error"], "url": entry["url"],
        "repeat_located": repeat["created"] is False, "note_files": notes(server),
    }) == {
        "status": "failed", "error": entry["error"],
        "url": f"https://www.bilibili.com/video/{fake_bilibili.BV_GONE}",
        "repeat_located": True, "note_files": [],
    }


def test_part_out_of_range_fails_explicitly_and_locates_on_resubmission(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached: the part does not exist
    server = start_collect(start_serve, fake_model, upstream)
    identity = identity_of(fake_bilibili.BV_CC, 5)
    entry_id = f"c-{hash12(identity)}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = http.post(ENTRIES, json={"url": f"{CANONICAL}?p=5"}).json()
        entry = result["entry"]
        repeat = http.post(ENTRIES, json={"url": f"{CANONICAL}?p=5&utm_source=feed"}).json()
    assert result["created"] is True
    assert entry["status"] == "failed" and entry["id"] == entry_id
    assert "分 P 不存在" in entry["error"] and "第 5 个" in entry["error"] and "1 个分 P" in entry["error"]
    assert entry["url"] == f"{CANONICAL}?p=5"  # the requested part stays on the record
    assert entry["note_path"] is None and entry["summary"] is None
    assert repeat["created"] is False and repeat["entry"]["id"] == entry_id
    assert notes(server) == [] and len(fake_model.requests) == 0
    assert save_manifest({
        "status": entry["status"], "error": entry["error"], "entry_id": entry_id,
        "repeat_located": repeat["created"] is False, "note_files": notes(server),
        "model_calls": len(fake_model.requests),
    }) == {
        "status": "failed", "error": entry["error"], "entry_id": entry_id,
        "repeat_located": True, "note_files": [], "model_calls": 0,
    }


def test_missing_extension_leaves_a_failed_entry_with_the_reason(start_serve, fake_model, save_manifest):
    server = start_serve(toml="[plugins]\nenabled = [\"collect\"]\n" + CORE_TOML.format(api_base=fake_model.api_base),
                         env=ENV)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = http.post(ENTRIES, json={"url": CANONICAL}).json()
        entry = result["entry"]
    assert result["created"] is True
    assert entry["status"] == "failed"
    assert "视频采集扩展未启用" in entry["error"] and "bili_meta" in entry["error"]
    assert entry["note_path"] is None and entry["summary"] is None
    assert entry["url"] == CANONICAL  # verbatim: the extension never answered
    assert notes(server) == [] and len(fake_model.requests) == 0
    assert save_manifest({
        "status": entry["status"], "error": entry["error"], "url": entry["url"], "note_files": notes(server),
    }) == {
        "status": "failed",
        "error": "视频采集扩展未启用：ark-bili 扩展没有提供 bili_meta 工具",
        "url": CANONICAL, "note_files": [],
    }


def test_model_failure_after_a_usable_subtitle_keeps_a_failed_entry(start_serve, fake_model, upstream, save_manifest):
    fake_model.status = 500
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        entry = http.post(ENTRIES, json={"url": CANONICAL}).json()["entry"]
        listed = http.get(ENTRIES).json()["entries"]
    assert entry["status"] == "failed"
    assert "摘要生成失败" in entry["error"]
    assert entry["note_path"] is None and entry["summary"] is None
    assert entry["url"] == CANONICAL  # the subtitle was in hand before the model failed
    # the LLM path retries a 500 on its own, so the exact call count is transport behavior;
    # the contract is the failed entry with its reason and no note
    assert notes(server) == [] and len(fake_model.requests) >= 1
    assert [item["id"] for item in listed] == [entry["id"]]
    assert save_manifest({
        "status": entry["status"], "failed_because": "摘要生成失败" in entry["error"],
        "note_files": notes(server), "model_attempted": len(fake_model.requests) >= 1,
    }) == {"status": "failed", "failed_because": True, "note_files": [], "model_attempted": True}


def test_started_transcription_leaves_the_entry_pending_with_its_job(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached: the transcript is not in hand yet
    server = start_collect(start_serve, fake_model, upstream, transcriber=TRANSCRIBER)
    identity = identity_of(fake_bilibili.BV_NONE)
    entry_id = f"c-{hash12(identity)}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        before = commit_count(server)
        result = http.post(ENTRIES, json={"url": f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"}).json()
        entry = result["entry"]
        delta = commit_count(server) - before
        listed = http.get(ENTRIES).json()["entries"]
    assert result["created"] is True
    assert entry["status"] == "pending" and entry["id"] == entry_id
    assert "本地转写已启动（任务 " in entry["error"] and "完成后自动生成摘要" in entry["error"]
    job = entry["error"].split("任务 ", 1)[1].split("）", 1)[0]
    assert job and all(c in "0123456789abcdef" for c in job)  # the extension's hex job id is recorded
    assert entry["transcribe_job"] == job  # the job also rides its own frontmatter key (issue 04)
    props = split_note((server.vault / COLLECT_DIR / f"{entry_id}.md").read_text(encoding="utf-8"))[0]
    assert props["transcribe_job"] == job  # on disk, where a retry reads it
    assert entry["note_path"] is None and entry["summary"] is None  # nothing fabricated while it waits
    assert entry["url"] == f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"
    assert delta == 1  # the claim and the pending settle are one snapshot
    assert [item["id"] for item in listed] == [entry_id]
    assert notes(server) == [] and len(fake_model.requests) == 0
    assert save_manifest({
        "status": entry["status"], "error": entry["error"], "job_recorded": bool(job),
        "job_key_recorded": entry["transcribe_job"] == job,
        "summary": entry["summary"], "note_path": entry["note_path"], "commit_delta": delta,
        "note_files": notes(server), "model_calls": len(fake_model.requests),
    }) == {
        "status": "pending", "error": entry["error"], "job_recorded": True,
        "job_key_recorded": True,
        "summary": None, "note_path": None, "commit_delta": 1,
        "note_files": [], "model_calls": 0,
    }


# --- issue: the read-only transcription status endpoint (the view's polling target) ---
# `GET /transcribe-status?id=<entry id>` answers one pending entry's recorded job state
# for the frontend's wait display: running with the extension's own stage and fraction,
# done with the state alone (the transcript body stays for the retry pipeline), failed
# with its reason, lost when the extension no longer knows the job. A pure read: it
# writes nothing and commits nothing, however often it is asked.

# Stand-ins shaped by the test: a gated transcription that keeps the job running with its
# progress until the gate file appears, and one that always fails.
GATED_MODULE = "collect_gated_transcriber"
FAILING_MODULE = "collect_failing_transcriber"


def gated_stub(gate):
    return (
        "import time\n"
        "from pathlib import Path\n"
        f"GATE = Path(r'{gate.as_posix()}')\n"
        "def transcribe(request, progress):\n"
        "    progress('转写中', 0.5)\n"
        "    while not GATE.exists():\n"
        "        time.sleep(0.05)\n"
        "    return [{'from': 1.0, 'content': '替身转写的文本'}]\n"
    )


FAILING_STUB = (
    "def transcribe(request, progress):\n"
    "    raise RuntimeError('替身转写失败')\n"
)


def status(http, entry_id):
    response = http.get(STATUS, params={"id": entry_id})
    return response.status_code, response.json()


def poll_status_until(http, entry_id, predicate, *, deadline_seconds=15):
    """Ask the status endpoint until the answer matches `predicate`; the stand-in
    transcriber thread runs alongside the test, so its states arrive within its own
    ticks - the polling loop here is the test's, never the service's."""
    deadline = time.monotonic() + deadline_seconds
    while True:
        code, answer = status(http, entry_id)
        if predicate(answer):
            return code, answer
        if time.monotonic() > deadline:
            raise AssertionError(f"the transcription status never matched: {answer}")
        time.sleep(0.05)


def manual_pending_entry(entry_id, job):
    """A hand-written pending entry, for the shapes the pipeline cannot produce itself:
    a pending record with no job key, and one with a job while no extension is enabled."""
    props = {
        "id": entry_id, "url": "https://www.bilibili.com/video/BV1manual001",
        "title": "手动等待条目", "source": "bili", "status": "pending",
        "created_at": "2026-11-22T09:00:00+08:00",
        "summary": None, "note_path": None,
        "error": "本地转写已启动（任务 manualjob01），完成后自动生成摘要",
    }
    if job is not None:
        props["transcribe_job"] = job
    props.update({"lifecycle": "active", "category": None, "tags": []})
    return f"---\n{yaml.safe_dump(props, sort_keys=False, allow_unicode=True)}---\n"


def test_transcribe_status_reports_running_progress_and_writes_nothing(
        start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached: a status ask is a pure read
    with tempfile.TemporaryDirectory() as tmp:
        gate = Path(tmp) / "gate"  # never opened: the job keeps running with its progress
        server = start_collect(start_serve, fake_model, upstream,
                               stub=(GATED_MODULE, gated_stub(gate)))
        with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
            entry = http.post(
                ENTRIES, json={"url": f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"}).json()["entry"]
            entry_id = entry["id"]
            assert entry["status"] == "pending" and entry["transcribe_job"]
            before = commit_count(server)
            code, answer = poll_status_until(
                http, entry_id,
                lambda a: bool(a["job"]) and a["job"]["state"] == "running"
                and a["job"]["progress"] and a["job"]["progress"]["stage"] == "转写中")
            delta = commit_count(server) - before
            again_code, again = status(http, entry_id)
            delta_again = commit_count(server) - before - delta
            listed = http.get(ENTRIES).json()["entries"]
    assert code == 200 and again_code == 200
    assert answer["id"] == entry_id and again["id"] == entry_id
    job = answer["job"]
    assert job["state"] == "running"
    assert job["progress"] == {"stage": "转写中", "fraction": 0.5}  # the extension's own report, as-is
    assert "transcript" not in job  # the body never rides the status answer
    assert delta == 0 and delta_again == 0  # a pure read: no write, no snapshot, however often it polls
    assert [item["id"] for item in listed] == [entry_id] and listed[0]["status"] == "pending"
    assert notes(server) == [] and len(fake_model.requests) == 0
    assert save_manifest({
        "state": job["state"], "progress": job["progress"],
        "transcript_stripped": "transcript" not in job,
        "commit_delta": delta, "commit_delta_of_second_ask": delta_again,
        "note_files": notes(server), "model_calls": len(fake_model.requests),
    }) == {
        "state": "running", "progress": {"stage": "转写中", "fraction": 0.5},
        "transcript_stripped": True,
        "commit_delta": 0, "commit_delta_of_second_ask": 0,
        "note_files": [], "model_calls": 0,
    }


def test_transcribe_status_of_a_finished_job_answers_state_alone(
        start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached: the status ask is a pure read
    with tempfile.TemporaryDirectory() as tmp:
        gate = Path(tmp) / "gate"
        server = start_collect(start_serve, fake_model, upstream,
                               stub=(GATED_MODULE, gated_stub(gate)))
        with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
            entry_id = http.post(
                ENTRIES, json={"url": f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"}).json()["entry"]["id"]
            gate.write_text("open", encoding="utf-8")  # the stand-in finishes at last
            before = commit_count(server)
            code, answer = poll_status_until(
                http, entry_id, lambda a: bool(a["job"]) and a["job"]["state"] == "done")
            delta = commit_count(server) - before
    assert code == 200
    assert answer["job"] == {"state": "done"}  # the state alone: no transcript, no progress
    assert delta == 0
    assert notes(server) == [] and len(fake_model.requests) == 0  # the text stays for the retry pipeline
    assert save_manifest({
        "job": answer["job"], "commit_delta": delta,
        "note_files": notes(server), "model_calls": len(fake_model.requests),
    }) == {
        "job": {"state": "done"}, "commit_delta": 0,
        "note_files": [], "model_calls": 0,
    }


def test_transcribe_status_of_a_failed_job_carries_the_reason(
        start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached
    server = start_collect(start_serve, fake_model, upstream,
                           stub=(FAILING_MODULE, FAILING_STUB))
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        entry_id = http.post(
            ENTRIES, json={"url": f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"}).json()["entry"]["id"]
        before = commit_count(server)
        code, answer = poll_status_until(
            http, entry_id, lambda a: bool(a["job"]) and a["job"]["state"] == "failed")
        delta = commit_count(server) - before
    assert code == 200
    assert answer["job"] == {"state": "failed", "failure": "替身转写失败"}  # the tool's own reason
    assert delta == 0
    assert notes(server) == [] and len(fake_model.requests) == 0
    assert save_manifest({
        "job": answer["job"], "commit_delta": delta,
        "note_files": notes(server), "model_calls": len(fake_model.requests),
    }) == {
        "job": {"state": "failed", "failure": "替身转写失败"}, "commit_delta": 0,
        "note_files": [], "model_calls": 0,
    }


def test_transcribe_status_after_a_restart_reports_the_lost_job(
        start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    with tempfile.TemporaryDirectory() as tmp:
        gate = Path(tmp) / "gate"  # never opened: the job is still running when the restart lands
        server = start_collect(start_serve, fake_model, upstream,
                               stub=(GATED_MODULE, gated_stub(gate)))
        with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
            entry_id = http.post(
                ENTRIES, json={"url": f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"}).json()["entry"]["id"]
            server.restart()  # the extension's in-memory jobs die with the old process
            before = commit_count(server)
            code, answer = status(http, entry_id)
            delta = commit_count(server) - before
    assert code == 200  # an unknown job is a state of the wait, never a 500
    assert answer == {"id": entry_id, "job": {"state": "lost"}}
    assert delta == 0
    assert save_manifest({"job": answer["job"], "commit_delta": delta}) == {
        "job": {"state": "lost"}, "commit_delta": 0}


def test_transcribe_status_boundaries_answer_without_touching_the_vault(
        start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, upstream, files={
        f"{COLLECT_DIR}/c-pendingnojob01.md": manual_pending_entry("c-pendingnojob01", None)})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        failed = http.post(
            ENTRIES, json={"url": f"https://www.bilibili.com/video/{fake_bilibili.BV_GONE}"}).json()["entry"]
        assert failed["status"] == "failed" and failed["transcribe_job"] is None
        before = commit_count(server)
        failed_code, failed_answer = status(http, failed["id"])
        nojob_code, nojob_answer = status(http, "c-pendingnojob01")
        unknown_code, unknown = status(http, "c-doesnotexist0")
        blank_code, blank = status(http, "   ")
        missing_response = http.get(STATUS)  # no id query parameter at all
        missing_code, missing = missing_response.status_code, missing_response.json()
        delta = commit_count(server) - before
        listed = {item["id"]: item["status"] for item in http.get(ENTRIES).json()["entries"]}
    assert failed_code == 200 and failed_answer == {"id": failed["id"], "job": None}  # not a wait
    assert nojob_code == 200 and nojob_answer == {"id": "c-pendingnojob01", "job": None}  # no job recorded
    assert unknown_code == 400 and unknown["error"] == "no collect entry with id c-doesnotexist0"
    assert blank_code == 400 and missing_code == 400
    assert blank["error"] == missing["error"] == "id must be a collect entry ID"
    assert delta == 0  # every boundary answer, refusals included, writes nothing
    assert listed == {failed["id"]: "failed", "c-pendingnojob01": "pending"}
    assert len(fake_model.requests) == 0
    assert save_manifest({
        "answers": {"failed": failed_answer, "no_job": nojob_answer,
                    "unknown": unknown_code, "blank": blank_code, "missing": missing_code},
        "commit_delta": delta, "states_kept": listed,
    }) == {
        "answers": {"failed": {"id": failed["id"], "job": None},
                    "no_job": {"id": "c-pendingnojob01", "job": None},
                    "unknown": 400, "blank": 400, "missing": 400},
        "commit_delta": 0,
        "states_kept": {failed["id"]: "failed", "c-pendingnojob01": "pending"},
    }


def test_transcribe_status_without_the_extension_answers_job_null(start_serve, fake_model, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_serve(
        toml='[plugins]\nenabled = ["collect"]\n' + CORE_TOML.format(api_base=fake_model.api_base),
        env=ENV,
        files={f"{COLLECT_DIR}/c-pendingjob01.md": manual_pending_entry("c-pendingjob01", "manualjob01")})
    wait_for_scheduler_anchor(server)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        before = commit_count(server)
        code, answer = status(http, "c-pendingjob01")
        delta = commit_count(server) - before
    assert code == 200  # no ark-bili: there is no live source to ask, and that is not an error
    assert answer == {"id": "c-pendingjob01", "job": None}
    assert delta == 0
    assert save_manifest({"job": answer["job"], "commit_delta": delta}) == {
        "job": None, "commit_delta": 0}
