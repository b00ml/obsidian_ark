"""Collect's real plugin scheduler owns transcription continuation."""

import json
import os
import signal
import subprocess
import sys
import time

import httpx
import pytest
import yaml
from test_collect_bili_serve import (
    COLLECT_DIR,
    ENTRIES,
    FAILING_MODULE,
    FAILING_STUB,
    GATED_MODULE,
    MODEL_REPLY,
    NOTES_DIR,
    SUMMARY,
    commit_count,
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
GATED_EXTENSION = """
import asyncio
import os
import sys
from pathlib import Path

from ark_bili.config import load_settings
from ark_bili.server import create_server
from mcp.server.mcpserver.exceptions import ToolError

marker = Path.cwd().parent / "clock"
hold = marker.with_suffix(".hold")
held = marker.with_suffix(".held")
release = marker.with_suffix(".release")
server = create_server(load_settings(Path(sys.argv[-1]), os.environ))
original_call = server.call_tool

async def call(name, arguments, context=None):
    try:
        return await original_call(name, arguments, context)
    except ToolError:
        if name == "bili_transcribe_status" and hold.exists() and not held.exists():
            held.touch()
            while not release.exists():
                await asyncio.sleep(0.02)
        raise

server.call_tool = call
server.run("stdio")
"""

RACE_GATE_PATCH = """
from ark_core.extensions import KNOWN

KNOWN["ark-bili"] = "collect_gated_extension"
original_run = FastScheduler._run

async def run(self, job):
    await original_run(self, job)
    if marker.with_suffix(".release").exists():
        marker.with_suffix(".finished").touch()

FastScheduler._run = run
"""

# Hold the successful settlement at the Core tool boundary, after the real note
# write returned. The test kills the process there instead of racing a file poll.
SETTLE_GATE_PATCH = """
from ark_core.server import ArkServer

original_call = ArkServer.call_tool

async def call(self, name, arguments, context=None):
    if name == "set_props" and arguments.get("props", {}).get("status") == "success":
        marker.with_suffix(".held-settle").touch()
        while not marker.with_suffix(".release-settle").exists():
            await asyncio.sleep(0.02)
    return await original_call(self, name, arguments, context)

ArkServer.call_tool = call
"""


@pytest.fixture
def race_tick(collect_scheduler_tick, tmp_path):
    with (tmp_path / "sitecustomize.py").open("a", encoding="utf-8") as script:
        script.write(RACE_GATE_PATCH)
    return collect_scheduler_tick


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
    start_serve, fake_model, upstream_fixture, collect_scheduler_tick, tmp_path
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
        collect_scheduler_tick()
        assert wait_entry(http, entry["id"], "pending")["summary"] is None
        assert not fake_model.requests and notes(server) == []
        gate.touch()
        poll_status_until(
            http, entry["id"], lambda r: (r.get("job") or {}).get("state") == "done"
        )
        collect_scheduler_tick()
        done = wait_entry(http, entry["id"], "success")
        assert (
            done["summary"] == SUMMARY
            and done["transcribe_job"] == entry["transcribe_job"]
        )
        assert http.get(ENTRIES).json()["problems"] == []
        assert "替身转写的文本" in str(fake_model.requests[0]["messages"])
        assert "详细学习笔记" in str(fake_model.requests[0]["messages"])
        collect_scheduler_tick()
        assert wait_entry(http, entry["id"], "success") == done
        assert len(fake_model.requests) == 1 and len(notes(server)) == 1


@pytest.mark.parametrize("lost", [False, True], ids=["failed-job", "restart-lost-job"])
def test_scheduler_marks_failed_or_lost_job_retryable(
    start_serve, fake_model, upstream_fixture, collect_scheduler_tick, tmp_path, lost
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
        collect_scheduler_tick()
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


@pytest.mark.parametrize("note_written", [False, True], ids=["before-note", "after-note"])
def test_restart_settles_an_interrupted_claim_without_overwriting_a_note(
    start_serve, fake_model, upstream_fixture, collect_scheduler_tick, tmp_path,
    save_manifest, note_written,
):
    if note_written:
        with (tmp_path / "sitecustomize.py").open("a", encoding="utf-8") as script:
            script.write(SETTLE_GATE_PATCH)
    fake_model.content = MODEL_REPLY
    gate = tmp_path / "gate"
    gate.touch()  # both the initial and any replacement job can complete
    server = start_collect(
        start_serve, fake_model, upstream_fixture, stub=(GATED_MODULE, gated_stub(gate))
    )

    def job_done(result):
        return (result.get("job") or {}).get("state") == "done"

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=25) as http:
        # Keep first-use template initialization outside the operation we interrupt.
        http.get("/v1/plugins/collect/templates").raise_for_status()
        response = http.post(ENTRIES, json={"url": VIDEO})
        response.raise_for_status()
        entry = response.json()["entry"]
        entry_id = entry["id"]
        patch = {"id": entry_id, "action": "retry"}
        poll_status_until(http, entry_id, job_done)

        # The scheduler claims and writes the entry just like a manual retry. Hold
        # either the external model response or the final Core settlement call.
        fake_model.hang = not note_written
        collect_scheduler_tick()
        assert wait_entry(http, entry_id, "processing")["transcribe_job"] == entry["transcribe_job"]
        deadline = time.monotonic() + 12
        while not fake_model.requests or (note_written and not (tmp_path / "clock.held-settle").exists()):
            assert time.monotonic() < deadline, "the interrupted run never reached the target boundary"
            time.sleep(0.05)
        note_path = f"{NOTES_DIR}/{notes(server)[0]}" if note_written else None
        original_note = (server.vault / note_path).read_bytes() if note_path else None

        if not note_written:
            # Another Core must not snapshot or remove a live operation's writes.
            before = commit_count(server)
            second = subprocess.run(
                [sys.executable, "-m", "ark_core", "serve"], cwd=server.vault,
                capture_output=True, text=True, encoding="utf-8", timeout=25,
            )
            assert second.returncode != 0 and "already serves" in second.stderr
            assert commit_count(server) == before
        refused = http.patch(ENTRIES, json=patch)
        assert refused.status_code == 400 and "正在处理中" in refused.json()["error"]

        pid = json.loads((server.vault / ".ark/core.lock").read_text(encoding="utf-8"))["pid"]
        os.kill(pid, signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)
        fake_model.hang = False
        fake_model.release.set()
        (tmp_path / "clock.release-settle").touch()
        server.restart()

        failed = http.get(ENTRIES).json()["entries"][0]
        assert failed["id"] == entry_id and failed["status"] == "failed"
        assert failed["transcribe_job"] == entry["transcribe_job"]
        assert failed["summary"] is None and failed["note_path"] is None
        assert "服务重启" in failed["error"] and "中断" in failed["error"]
        assert "摘要笔记" in failed["error"]
        if note_path:
            assert (server.vault / note_path).read_bytes() == original_note
        assert len(notes(server)) == note_written and len(fake_model.requests) == 1
        recovered = subprocess.check_output([
            "git", "-c", "core.quotePath=false", "log", "-1", "--format=", "--name-only",
            "--grep=Incomplete turn",
        ], cwd=server.vault, encoding="utf-8").splitlines()
        expected_paths = {entry["path"]}
        if note_path:
            expected_paths.add(note_path)
        assert set(recovered) == expected_paths

        if note_written:
            before_model_calls = len(fake_model.requests)
            response = http.patch(ENTRIES, json=patch)
            assert response.status_code == 400 and "摘要笔记已存在" in response.json()["error"]
            assert len(fake_model.requests) == before_model_calls == 1
            result = failed
            assert (server.vault / note_path).read_bytes() == original_note
        else:
            response = http.patch(ENTRIES, json=patch)
            response.raise_for_status()
            replacement = response.json()["entry"]
            assert replacement["status"] == "pending" and replacement["transcribe_job"] != entry["transcribe_job"]
            poll_status_until(http, entry_id, job_done)
            response = http.patch(ENTRIES, json=patch)
            response.raise_for_status()
            result = response.json()["entry"]
            assert result["status"] == "success"
    assert len(notes(server)) == 1
    assert save_manifest({"interrupted_status": failed["status"], "note_recovered": note_path in recovered,
                          "retry_status": result["status"], "note_count": len(notes(server))}) == {
        "interrupted_status": "failed", "note_recovered": note_written,
        "retry_status": "failed" if note_written else "success", "note_count": 1,
    }


def test_startup_recovers_processing_claim_without_transcribe_job(
    start_serve, fake_model, upstream_fixture,
):
    entry_id = "c-interrupted-no-job"
    record = {
        "id": entry_id,
        "url": VIDEO,
        "title": "Interrupted video",
        "source": "bili",
        "status": "processing",
        "created_at": "2026-11-23T00:00:00+00:00",
        "summary": None,
        "note_path": None,
        "error": None,
        "transcribe_job": None,
        "lifecycle": "active",
        "category": None,
        "tags": [],
        "template": "视频总结",
    }
    content = "---\n" + yaml.safe_dump(record, sort_keys=False, allow_unicode=True) + "---\n"
    server = start_collect(
        start_serve, fake_model, upstream_fixture,
        files={f"{COLLECT_DIR}/{entry_id}.md": content},
    )
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=15) as http:
        failed = wait_entry(http, entry_id, "failed")
        assert failed["transcribe_job"] is None
        assert failed["summary"] is None and failed["note_path"] is None
        assert "视频采集处理在完成前中断" in failed["error"] and "可手动重试" in failed["error"]
        assert not notes(server) and not fake_model.requests

def test_late_lost_job_cannot_overwrite_successful_manual_retry(
    start_serve,
    fake_model,
    upstream_fixture,
    race_tick,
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
        start_serve, fake_model, upstream_fixture, stub=(GATED_MODULE, gated_stub(gate)),
        files={"collect_gated_extension.py": GATED_EXTENSION},
    )
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=15) as http:
        response = http.post(ENTRIES, json={"url": VIDEO})
        response.raise_for_status()
        entry = response.json()["entry"]
        entry_id = entry["id"]
        server.restart()
        (tmp_path / "clock.hold").touch()
        race_tick()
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
            before_release = commit_count(server)
        finally:
            (tmp_path / "clock.release").touch()
        wait_marker("finished")
        assert wait_entry(http, entry_id, "success") == success
        assert commit_count(server) == before_release
        assert len(fake_model.requests) == 1 and len(notes(server)) == 1
