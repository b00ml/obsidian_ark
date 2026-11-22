"""Collect's real plugin scheduler owns transcription continuation."""

import time

import httpx
import pytest
from test_collect_bili_serve import (
    ENTRIES,
    FAILING_MODULE,
    FAILING_STUB,
    GATED_MODULE,
    MODEL_REPLY,
    SUMMARY,
    fake_bilibili,
    gated_stub,
    notes,
    poll_status_until,
    start_collect,
)
from ark_testkit import FakeUpstream


@pytest.fixture
def upstream_fixture():
    with FakeUpstream() as fake:
        fake_bilibili.install(fake)
        yield fake


VIDEO = f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}"
CLOCK_PATCH = """
import asyncio, os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from ark_agent import scheduling
from ark_core.extensions import Extensions
marker = Path(os.environ["COLLECT_TEST_CLOCK"])
def clock(): return datetime(2026, 11, 23, 9, tzinfo=timezone.utc) + timedelta(minutes=marker.stat().st_size)
async def sleep(delay):
    target = clock() + timedelta(seconds=delay)
    while clock() < target: await asyncio.sleep(0.02)
class FastScheduler(scheduling.Scheduler):
    def __init__(self): super().__init__(clock=clock, sleep=sleep)
scheduling.Scheduler = FastScheduler

# When armed, hold one real extension error at the transport boundary. Subsequent
# calls are untouched, so a manual retry can finish while the old result is in flight.
hold = marker.with_suffix(".hold")
held = marker.with_suffix(".held")
release = marker.with_suffix(".release")
finished = marker.with_suffix(".finished")
original_call = Extensions.call

async def call(self, tool, arguments):
    result = await original_call(self, tool, arguments)
    if tool == "bili_transcribe_status" and result.is_error and hold.exists() and not held.exists():
        held.touch()
        while not release.exists():
            await asyncio.sleep(0.02)
    return result

Extensions.call = call
original_run = FastScheduler._run

async def run(self, job):
    await original_run(self, job)
    if held.exists() and release.exists():
        finished.touch()

FastScheduler._run = run
"""


@pytest.fixture
def tick(tmp_path, monkeypatch):
    clock_file = tmp_path / "clock"
    clock_file.touch()
    (tmp_path / "sitecustomize.py").write_text(CLOCK_PATCH, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("COLLECT_TEST_CLOCK", str(clock_file))

    def advance():
        with clock_file.open("ab") as stream:
            stream.write(b".")

    return advance


def wait_entry(http, entry_id, status):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        response = http.get(ENTRIES)
        response.raise_for_status()
        entry = next(row for row in response.json()["entries"] if row["id"] == entry_id)
        if entry["status"] == status:
            return entry
        time.sleep(0.05)
    raise AssertionError(f"entry did not reach {status}")


def test_scheduler_continues_done_job_once_without_a_page(
    start_serve, fake_model, upstream_fixture, tick, tmp_path
):
    fake_model.content = MODEL_REPLY
    gate = tmp_path / "gate"
    server = start_collect(
        start_serve, fake_model, upstream_fixture, stub=(GATED_MODULE, gated_stub(gate))
    )
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=15) as http:
        response = http.post(ENTRIES, json={"url": VIDEO, "template": "详细学习笔记"})
        entry = response.json()["entry"]
        assert entry["status"] == "pending" and entry["transcribe_job"]
        poll_status_until(
            http, entry["id"], lambda r: (r.get("job") or {}).get("state") == "running"
        )
        tick()
        assert wait_entry(http, entry["id"], "pending")["summary"] is None
        assert not fake_model.requests and notes(server) == []
        gate.touch()
        poll_status_until(
            http, entry["id"], lambda r: (r.get("job") or {}).get("state") == "done"
        )
        tick()
        done = wait_entry(http, entry["id"], "success")
        assert (
            done["summary"] == SUMMARY
            and done["transcribe_job"] == entry["transcribe_job"]
        )
        assert http.get(ENTRIES).json()["problems"] == []
        assert "替身转写的文本" in str(fake_model.requests[0]["messages"])
        assert "详细学习笔记" in str(fake_model.requests[0]["messages"])
        tick()
        assert wait_entry(http, entry["id"], "success") == done
        assert len(fake_model.requests) == 1 and len(notes(server)) == 1


@pytest.mark.parametrize("lost", [False, True], ids=["failed-job", "restart-lost-job"])
def test_scheduler_marks_failed_or_lost_job_retryable(
    start_serve, fake_model, upstream_fixture, tick, tmp_path, lost
):
    stub = (
        (GATED_MODULE, gated_stub(tmp_path / "never-opened"))
        if lost
        else (FAILING_MODULE, FAILING_STUB)
    )
    server = start_collect(start_serve, fake_model, upstream_fixture, stub=stub)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=15) as http:
        entry = http.post(ENTRIES, json={"url": VIDEO}).json()["entry"]
        assert entry["status"] == "pending"
        if lost:
            server.restart()
            expected = "未知的转写任务"
        else:
            poll_status_until(
                http,
                entry["id"],
                lambda r: (r.get("job") or {}).get("state") == "failed",
            )
            expected = "替身转写失败"
        tick()
        failed = wait_entry(http, entry["id"], "failed")
        assert (
            expected in failed["error"]
            and failed["summary"] is None
            and failed["note_path"] is None
        )
        assert not notes(server) and not fake_model.requests
        retry = http.patch(ENTRIES, json={"id": entry["id"], "action": "retry"})
        retry.raise_for_status()
        assert retry.json()["entry"]["status"] == "pending"


def test_late_lost_job_cannot_overwrite_successful_manual_retry(
    start_serve,
    fake_model,
    upstream_fixture,
    tick,
    tmp_path,
):
    def wait_marker(suffix):
        marker = tmp_path / f"clock.{suffix}"
        deadline = time.monotonic() + 12
        while not marker.exists():
            assert time.monotonic() < deadline, f"scheduler did not reach {suffix}"
            time.sleep(0.05)

    fake_model.content = MODEL_REPLY
    gate = tmp_path / "gate"
    server = start_collect(
        start_serve, fake_model, upstream_fixture, stub=(GATED_MODULE, gated_stub(gate))
    )
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=15) as http:
        response = http.post(ENTRIES, json={"url": VIDEO})
        response.raise_for_status()
        entry = response.json()["entry"]
        entry_id = entry["id"]
        server.restart()
        (tmp_path / "clock.hold").touch()
        tick()
        wait_marker("held")
        try:
            patch = {"id": entry_id, "action": "retry"}
            response = http.patch(ENTRIES, json=patch)
            response.raise_for_status()
            replacement = response.json()["entry"]
            assert replacement["status"] == "pending"
            assert replacement["transcribe_job"] != entry["transcribe_job"]
            gate.touch()
            poll_status_until(
                http, entry_id, lambda r: (r.get("job") or {}).get("state") == "done"
            )
            response = http.patch(ENTRIES, json=patch)
            response.raise_for_status()
            success = response.json()["entry"]
            assert success["status"] == "success"
        finally:
            (tmp_path / "clock.release").touch()
        wait_marker("finished")
        assert wait_entry(http, entry_id, "success") == success
        assert len(fake_model.requests) == 1 and len(notes(server)) == 1
