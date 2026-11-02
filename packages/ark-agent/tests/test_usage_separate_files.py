"""Tests for separate agent daily usage file."""

import json
from datetime import date
from pathlib import Path

import pytest


@pytest.fixture
def vault(tmp_path):
    """Create a temporary vault."""
    return tmp_path


def test_usage_tracker_creates_separate_daily_file(vault):
    """Daily usage should be in agent-daily-usage.json, not agent-usage.json."""
    from ark_agent.usage import UsageTracker

    tracker = UsageTracker(vault)
    tracker.add_tokens("session-1", 100)

    # Check daily usage file exists
    daily_file = vault / ".ark" / "agent-daily-usage.json"
    assert daily_file.exists()

    # Check daily usage is recorded
    with daily_file.open("r") as f:
        daily_data = json.load(f)

    assert daily_data["date"] == str(date.today())
    assert daily_data["tokens"] == 100


def test_usage_tracker_sessions_only_in_memory(vault):
    """Session usage should not be persisted to disk."""
    from ark_agent.usage import UsageTracker

    tracker = UsageTracker(vault)
    tracker.add_tokens("session-1", 100)

    # Session usage should be in memory
    assert tracker.get_session_tokens("session-1") == 100

    # But no session usage file should exist
    session_file = vault / ".ark" / "agent-usage.json"
    if session_file.exists():
        with session_file.open("r") as f:
            content = json.load(f)
        # If file exists, it should not contain session data
        assert "sessions" not in content or content["sessions"] == {}


def test_usage_tracker_daily_separate_from_extract(vault):
    """Agent daily usage in agent-daily-usage.json, not extract-usage.json."""
    from ark_agent.usage import UsageTracker

    # Create fake extract usage file
    extract_file = vault / ".ark" / "extract-usage.json"
    extract_file.parent.mkdir(exist_ok=True)
    with extract_file.open("w") as f:
        json.dump({"date": str(date.today()), "tokens": 500}, f)

    # Add agent usage
    tracker = UsageTracker(vault)
    tracker.add_tokens("session-1", 100)

    # Extract usage unchanged
    with extract_file.open("r") as f:
        extract_data = json.load(f)
    assert extract_data["tokens"] == 500

    # Agent usage in separate file
    daily_file = vault / ".ark" / "agent-daily-usage.json"
    with daily_file.open("r") as f:
        daily_data = json.load(f)
    assert daily_data["tokens"] == 100


def test_usage_tracker_resets_daily_on_date_change(vault):
    """Daily usage should reset when date changes."""
    from ark_agent.usage import UsageTracker

    tracker = UsageTracker(vault)

    # Set up yesterday's usage
    daily_file = vault / ".ark" / "agent-daily-usage.json"
    daily_file.parent.mkdir(exist_ok=True)
    with daily_file.open("w") as f:
        json.dump({"date": "2024-01-01", "tokens": 500}, f)

    # Add tokens today
    tracker.add_tokens("session-1", 100)

    # Should have reset
    assert tracker.get_daily_tokens() == 100

    with daily_file.open("r") as f:
        daily_data = json.load(f)
    assert daily_data["date"] == str(date.today())
    assert daily_data["tokens"] == 100


def test_check_budget_does_not_deadlock(vault):
    """check_budget must return (it reads daily usage while holding the lock)."""
    import threading

    from ark_agent.usage import UsageTracker

    tracker = UsageTracker(vault)
    result = []
    t = threading.Thread(target=lambda: result.append(tracker.check_budget("s", 10, 10)), daemon=True)
    t.start()
    t.join(timeout=5)

    assert result == [(True, "")]
