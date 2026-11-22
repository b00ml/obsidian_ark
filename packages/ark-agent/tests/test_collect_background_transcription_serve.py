"""Collect's real plugin scheduler owns transcription continuation."""

import time

import httpx
import pytest
from test_collect_bili_serve import (
    ENTRIES, FAILING_MODULE, FAILING_STUB, GATED_MODULE, MODEL_REPLY, SUMMARY,
    fake_bilibili, gated_stub, notes, poll_status_until, start_collect,
)
from ark_testkit import FakeUpstream


@pytest.fixture
def upstream_fixture():
    with FakeUpstream() as fake:
        fake_bilibili.install(fake)
        yield fake

VIDEO = f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"


def wait_entry(http, entry_id, status):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        response = http.get(ENTRIES)
        response.raise_for_status()
        entry = next(row for row in response.json()["entries"] if row["id"] == entry_id)
        if entry["status"] == status: return entry
        time.sleep(0.05)
    raise AssertionError(f"entry did not reach {status}")


def test_scheduler_continues_done_job_once_without_a_page(
        start_serve, fake_model, upstream_fixture, collect_scheduler_tick, tmp_path):
    fake_model.content = MODEL_REPLY
    gate = tmp_path / "gate"
    server = start_collect(start_serve, fake_model, upstream_fixture, stub=(GATED_MODULE, gated_stub(gate)))
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=15) as http:
        response = http.post(ENTRIES, json={"url": VIDEO, "template": "详细学习笔记"})
        entry = response.json()["entry"]
        assert entry["status"] == "pending" and entry["transcribe_job"]
        poll_status_until(http, entry["id"], lambda r: (r.get("job") or {}).get("state") == "running")
        collect_scheduler_tick()
        assert wait_entry(http, entry["id"], "pending")["summary"] is None
        assert not fake_model.requests and notes(server) == []
        gate.touch()
        poll_status_until(http, entry["id"], lambda r: (r.get("job") or {}).get("state") == "done")
        collect_scheduler_tick()
        done = wait_entry(http, entry["id"], "success")
        assert done["summary"] == SUMMARY and done["transcribe_job"] == entry["transcribe_job"]
        assert http.get(ENTRIES).json()["problems"] == []
        assert "替身转写的文本" in str(fake_model.requests[0]["messages"])
        assert "详细学习笔记" in str(fake_model.requests[0]["messages"])
        collect_scheduler_tick()
        assert wait_entry(http, entry["id"], "success") == done
        assert len(fake_model.requests) == 1 and len(notes(server)) == 1


@pytest.mark.parametrize("lost", [False, True], ids=["failed-job", "restart-lost-job"])
def test_scheduler_marks_failed_or_lost_job_retryable(
        start_serve, fake_model, upstream_fixture, collect_scheduler_tick, tmp_path, lost):
    stub = (GATED_MODULE, gated_stub(tmp_path / "never-opened")) if lost else (FAILING_MODULE, FAILING_STUB)
    server = start_collect(start_serve, fake_model, upstream_fixture, stub=stub)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=15) as http:
        entry = http.post(ENTRIES, json={"url": VIDEO}).json()["entry"]
        assert entry["status"] == "pending"
        if lost:
            server.restart()
            expected = "未知的转写任务"
        else:
            poll_status_until(http, entry["id"], lambda r: (r.get("job") or {}).get("state") == "failed")
            expected = "替身转写失败"
        collect_scheduler_tick()
        failed = wait_entry(http, entry["id"], "failed")
        assert expected in failed["error"] and failed["summary"] is None and failed["note_path"] is None
        assert not notes(server) and not fake_model.requests
        retry = http.patch(ENTRIES, json={"id": entry["id"], "action": "retry"})
        retry.raise_for_status()
        assert retry.json()["entry"]["status"] == "pending"
