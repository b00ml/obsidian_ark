"""Tests for detailed run log functionality."""

import json
import os
from pathlib import Path

import pytest


@pytest.fixture
def vault(tmp_path):
    """Create a temporary vault."""
    return tmp_path


def test_run_log_records_turn_start(vault):
    """RunLog should record turn start with session_id and timestamp."""
    from ark_agent.run_log import RunLog

    log = RunLog(vault)
    log.start_turn(session_id="test-session-1", messages=[{"role": "user", "content": "Hello"}])

    # Read log file
    log_file = vault / ".ark" / "agent-runs.jsonl"
    assert log_file.exists()

    with log_file.open("r") as f:
        lines = f.readlines()

    assert len(lines) == 1
    entry = json.loads(lines[0])

    assert entry["type"] == "turn_start"
    assert entry["session_id"] == "test-session-1"
    assert "timestamp" in entry
    assert "id" in entry


def test_run_log_records_tool_call(vault):
    """RunLog should record each tool call with name, args, and success."""
    from ark_agent.run_log import RunLog

    log = RunLog(vault)
    turn_id = log.start_turn(session_id="test-session-1", messages=[])

    log.record_tool_call(
        turn_id=turn_id,
        tool_name="read_note",
        arguments={"path": "test.md"},
        success=True,
    )

    # Read log file
    log_file = vault / ".ark" / "agent-runs.jsonl"
    with log_file.open("r") as f:
        lines = f.readlines()

    assert len(lines) == 2  # turn_start + tool_call
    entry = json.loads(lines[1])

    assert entry["type"] == "tool_call"
    assert entry["turn_id"] == turn_id
    assert entry["tool_name"] == "read_note"
    assert entry["arguments"] == {"path": "test.md"}
    assert entry["success"] is True


def test_run_log_records_turn_end_with_usage(vault):
    """RunLog should record turn end with token usage."""
    from ark_agent.run_log import RunLog

    log = RunLog(vault)
    turn_id = log.start_turn(session_id="test-session-1", messages=[])

    log.end_turn(turn_id=turn_id, input_tokens=150, output_tokens=200, error=None)

    # Read log file
    log_file = vault / ".ark" / "agent-runs.jsonl"
    with log_file.open("r") as f:
        lines = f.readlines()

    assert len(lines) == 2  # turn_start + turn_end
    entry = json.loads(lines[1])

    assert entry["type"] == "turn_end"
    assert entry["turn_id"] == turn_id
    assert entry["input_tokens"] == 150
    assert entry["output_tokens"] == 200
    assert "error" not in entry


def test_run_log_redacts_env_credentials(vault):
    """RunLog should replace env credential values with placeholders."""
    from ark_agent.run_log import RunLog

    # Set env var with fake API key
    os.environ["TEST_API_KEY"] = "sk-test-secret-12345"

    try:
        log = RunLog(vault)
        turn_id = log.start_turn(session_id="test-session-1", messages=[])

        log.record_tool_call(
            turn_id=turn_id,
            tool_name="call_api",
            arguments={"api_key": "sk-test-secret-12345", "url": "https://api.example.com"},
            success=True,
        )

        # Read log file
        log_file = vault / ".ark" / "agent-runs.jsonl"
        with log_file.open("r") as f:
            content = f.read()

        # Should not contain the actual secret
        assert "sk-test-secret-12345" not in content

        # Should contain a placeholder
        lines = content.strip().split("\n")
        tool_call_entry = json.loads(lines[1])
        assert tool_call_entry["arguments"]["api_key"] == "$TEST_API_KEY"
        assert tool_call_entry["arguments"]["url"] == "https://api.example.com"

    finally:
        del os.environ["TEST_API_KEY"]


def test_run_log_never_logs_authorization_header(vault):
    """RunLog should never log Authorization headers."""
    from ark_agent.run_log import RunLog

    log = RunLog(vault)
    turn_id = log.start_turn(session_id="test-session-1", messages=[])

    log.record_tool_call(
        turn_id=turn_id,
        tool_name="http_request",
        arguments={
            "url": "https://api.example.com",
            "headers": {"Authorization": "Bearer secret-token", "Content-Type": "application/json"},
        },
        success=True,
    )

    # Read log file
    log_file = vault / ".ark" / "agent-runs.jsonl"
    with log_file.open("r") as f:
        content = f.read()

    # Should not contain Authorization field
    assert "secret-token" not in content
    assert "Authorization" not in content

    # But should keep other headers
    lines = content.strip().split("\n")
    tool_call_entry = json.loads(lines[1])
    assert "Content-Type" in tool_call_entry["arguments"]["headers"]
    assert "Authorization" not in tool_call_entry["arguments"]["headers"]


def test_run_log_multiple_turns_same_session(vault):
    """RunLog should handle multiple turns for the same session."""
    from ark_agent.run_log import RunLog

    log = RunLog(vault)

    # Turn 1
    turn1_id = log.start_turn(session_id="test-session-1", messages=[])
    log.end_turn(turn_id=turn1_id, input_tokens=100, output_tokens=50, error=None)

    # Turn 2
    turn2_id = log.start_turn(session_id="test-session-1", messages=[])
    log.record_tool_call(turn_id=turn2_id, tool_name="test", arguments={}, success=True)
    log.end_turn(turn_id=turn2_id, input_tokens=200, output_tokens=100, error=None)

    # Read log file
    log_file = vault / ".ark" / "agent-runs.jsonl"
    with log_file.open("r") as f:
        lines = f.readlines()

    # Should have 5 entries: turn1_start, turn1_end, turn2_start, tool_call, turn2_end
    assert len(lines) == 5

    entries = [json.loads(line) for line in lines]
    assert entries[0]["type"] == "turn_start"
    assert entries[1]["type"] == "turn_end"
    assert entries[2]["type"] == "turn_start"
    assert entries[3]["type"] == "tool_call"
    assert entries[4]["type"] == "turn_end"
