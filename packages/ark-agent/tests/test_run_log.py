"""Tests for run log writing."""

import json
from pathlib import Path

import pytest

from ark_agent.run_log import RunLog


def test_run_log_writes_entry_to_jsonl(tmp_path: Path):
    """RunLog writes entries to .ark/agent-runs.jsonl."""
    vault = tmp_path / "vault"
    vault.mkdir()

    run_log = RunLog(vault)
    run_log.write_entry(
        session_id="sess-123",
        input_tokens=100,
        output_tokens=50,
        budget_ok=True,
    )

    log_file = vault / ".ark" / "agent-runs.jsonl"
    assert log_file.exists()

    lines = log_file.read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 1

    entry = json.loads(lines[0])
    assert entry["session_id"] == "sess-123"
    assert entry["input_tokens"] == 100
    assert entry["output_tokens"] == 50
    assert entry["budget_ok"] is True
    assert "id" in entry
    assert "timestamp" in entry


def test_run_log_includes_error_field(tmp_path: Path):
    """RunLog includes error field when provided."""
    vault = tmp_path / "vault"
    vault.mkdir()

    run_log = RunLog(vault)
    run_log.write_entry(
        session_id="sess-456",
        input_tokens=0,
        output_tokens=0,
        budget_ok=False,
        error="Daily token limit reached (5000/5000)",
    )

    log_file = vault / ".ark" / "agent-runs.jsonl"
    lines = log_file.read_text(encoding="utf-8").strip().split("\n")
    entry = json.loads(lines[0])

    assert entry["budget_ok"] is False
    assert entry["error"] == "Daily token limit reached (5000/5000)"


def test_run_log_appends_multiple_entries(tmp_path: Path):
    """RunLog appends entries without overwriting."""
    vault = tmp_path / "vault"
    vault.mkdir()

    run_log = RunLog(vault)
    run_log.write_entry("sess-1", 10, 5, True)
    run_log.write_entry("sess-2", 20, 10, True)

    log_file = vault / ".ark" / "agent-runs.jsonl"
    lines = log_file.read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 2

    entry1 = json.loads(lines[0])
    entry2 = json.loads(lines[1])
    assert entry1["session_id"] == "sess-1"
    assert entry2["session_id"] == "sess-2"
