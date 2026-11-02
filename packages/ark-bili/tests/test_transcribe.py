"""Local transcription: start returns a job id at once, status reports progress and the text.

Real transcription (yt-dlp, faster-whisper) is never run here. Where the optional
dependencies are missing, the extension's real "unavailable" path is tested; the job
flow runs against `fake_transcriber`, which the extension loads through its test-only
`ARK_BILI_TRANSCRIBER` override.
"""

import importlib.util
import json
import time

import fake_bilibili as fb
import pytest

OPTIONAL_INSTALLED = all(importlib.util.find_spec(m) for m in ("faster_whisper", "yt_dlp"))
needs_missing_deps = pytest.mark.skipif(OPTIONAL_INSTALLED, reason="the optional transcription dependencies are installed")


def status(session, job: str) -> dict:
    return json.loads(session.text("bili_transcribe_status", job=job))


def wait_for(session, job: str, state: str, stage: str | None = None, timeout: float = 20) -> dict:
    """Poll status until the job is in `state` (and, while running, in `stage`)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = status(session, job)
        if result["state"] == state and (stage is None or result.get("progress", {}).get("stage") == stage):
            return result
        time.sleep(0.1)
    raise AssertionError(f"job is {result} after {timeout}s, wanted {state} {stage or ''}")


@needs_missing_deps
def test_start_reports_unavailable_without_the_optional_dependencies(bili, upstream):
    result = bili.call("bili_transcribe_start", url=fb.BV_NONE)

    assert result.is_error
    message = result.content[0].text
    assert "本地转写不可用" in message
    assert "transcribe" in message  # names the optional dependency group to install
    assert upstream.requests == []  # reported before any work or network call


@needs_missing_deps
def test_subtitle_tools_still_work_without_the_optional_dependencies(bili):
    names = {tool.name for tool in bili.tools()}

    assert {"bili_meta", "bili_transcript", "bili_transcribe_start", "bili_transcribe_status"} <= names
    assert json.loads(bili.text("bili_transcript", url=fb.BV_CC))["source"] == "CC"


def test_start_returns_a_job_id_and_status_follows_the_job_to_the_full_text(start_bili, gate):
    with start_bili(transcriber=True).session() as host:
        started = json.loads(host.text("bili_transcribe_start", url=fb.BV_NONE))
        job = started["job"]
        assert started["state"] == "running"

        running = wait_for(host, job, "running", stage="转写中")
        assert 0 < running["progress"]["fraction"] < 1
        assert "transcript" not in running

        gate.open()
        done = wait_for(host, job, "done")

    assert done["source"] == "本地转写"
    assert done["transcript"] == "[0:01] 本地转写的第一句\n[1:05] 本地转写的第二句"
    assert done["bvid"] == fb.BV_NONE and done["page"] == 1


def test_start_passes_the_requested_page_to_the_transcriber(start_bili, gate):
    gate.open()
    with start_bili(transcriber=True).session() as host:
        job = json.loads(host.text("bili_transcribe_start", url=fb.BV_MULTI, page=2))["job"]
        done = wait_for(host, job, "done")

    assert done["page"] == 2
    assert "第 2 页" in done["transcript"]


def test_every_result_says_the_job_is_lost_when_the_process_exits(start_bili, gate):
    with start_bili(transcriber=True).session() as host:
        started = json.loads(host.text("bili_transcribe_start", url=fb.BV_NONE))
        gate.open()
        done = wait_for(host, started["job"], "done")

    assert "进程退出后任务会丢失" in started["note"]
    assert "进程退出后任务会丢失" in done["note"]


def test_failed_job_returns_the_reason(start_bili, gate):
    gate.open()
    with start_bili(transcriber=True).session() as host:
        job = json.loads(host.text("bili_transcribe_start", url=fb.BV_MISMATCH))["job"]
        failed = wait_for(host, job, "failed")

    assert "Whisper 未识别到有效文本" in failed["failure"]
    assert "transcript" not in failed


def test_unknown_job_id_is_an_error(start_bili):
    with start_bili(transcriber=True).session() as host:
        result = host.call("bili_transcribe_status", job="no-such-job")

    assert result.is_error
    assert "no-such-job" in result.content[0].text


def test_job_does_not_survive_a_restart_of_the_extension(start_bili, gate):
    gate.open()
    ext = start_bili(transcriber=True)
    with ext.session() as host:
        job = json.loads(host.text("bili_transcribe_start", url=fb.BV_NONE))["job"]
        wait_for(host, job, "done")

    result = ext.call("bili_transcribe_status", job=job)

    assert result.is_error
    assert "进程退出后任务会丢失" in result.content[0].text


def test_start_rejects_a_non_bilibili_link_and_a_missing_page(start_bili):
    with start_bili(transcriber=True).session() as host:
        assert host.call("bili_transcribe_start", url="https://example.com/video/1").is_error
        assert host.call("bili_transcribe_start", url=fb.BV_CC, page=2).is_error
