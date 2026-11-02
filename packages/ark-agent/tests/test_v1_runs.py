"""Tests for GET /v1/runs endpoint."""

import pytest
from pathlib import Path


@pytest.fixture
def runs_client(tmp_path: Path, fake_model):
    """Create FastAPI TestClient for v1 routes with a test vault."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from ark_agent.sessions import SessionManager
    from ark_agent.usage import UsageTracker
    from ark_agent.v1 import create_router
    from ark_core.config import load_config

    # Create vault with config
    vault = tmp_path / "vault"
    vault.mkdir()

    (vault / "ark.toml").write_text(
        f"""
vault = "."

[model]
chat = "openai/fake"
chat_api_base = "{fake_model.api_base}"

[budget.agent]
session_tokens = 10000
daily_tokens = 100000
""",
        encoding="utf-8",
    )

    config = load_config(vault / "ark.toml")
    session_manager = SessionManager(config, vault, timeout_minutes=30)
    usage_tracker = UsageTracker(vault)
    router = create_router(config, session_manager, usage_tracker)

    app = FastAPI()
    app.include_router(router)

    return TestClient(app), vault


def test_get_runs_returns_empty_list_when_no_logs(runs_client):
    """GET /v1/runs returns empty list when log file doesn't exist."""
    client, vault = runs_client
    response = client.get("/v1/runs?session_id=sess-123")

    assert response.status_code == 200
    data = response.json()
    assert data["runs"] == []


def test_get_runs_returns_entries_for_session(runs_client):
    """GET /v1/runs returns entries for specified session_id."""
    client, vault = runs_client

    log_file = vault / ".ark" / "agent-runs.jsonl"
    log_file.write_text(
        '{"id":"run-1","session_id":"sess-123","timestamp":"2024-01-01T10:00:00Z","input_tokens":100,"output_tokens":50,"budget_ok":true}\n'
        '{"id":"run-2","session_id":"sess-456","timestamp":"2024-01-01T10:05:00Z","input_tokens":200,"output_tokens":100,"budget_ok":true}\n'
        '{"id":"run-3","session_id":"sess-123","timestamp":"2024-01-01T10:10:00Z","input_tokens":150,"output_tokens":75,"budget_ok":false,"error":"Daily limit"}\n'
    )

    response = client.get("/v1/runs?session_id=sess-123")

    assert response.status_code == 200
    data = response.json()
    runs = data["runs"]

    assert len(runs) == 2
    assert runs[0]["id"] == "run-1"
    assert runs[0]["session_id"] == "sess-123"
    assert runs[1]["id"] == "run-3"
    assert runs[1]["error"] == "Daily limit"


def test_get_runs_requires_session_id(runs_client):
    """GET /v1/runs requires session_id query parameter."""
    client, vault = runs_client
    response = client.get("/v1/runs")

    assert response.status_code == 422  # Validation error
