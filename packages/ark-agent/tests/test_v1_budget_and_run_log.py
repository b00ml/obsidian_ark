"""Ticket 03 via /v1: agent budget enforcement, usage accounting, run log."""

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ark_agent.sessions import SessionManager
from ark_agent.usage import UsageTracker
from ark_agent.v1 import create_router
from ark_core.config import load_config
from ark_core.server import create_server

SECRET = "sk-test-secret-value-98765"


def make_client(tmp_path: Path, fake_model, budget: str):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "ark.toml").write_text(
        f'vault = "."\n\n[model]\nchat = "openai/fake"\nchat_api_base = "{fake_model.api_base}"\n\n{budget}',
        encoding="utf-8",
    )
    config = load_config(vault / "ark.toml")
    tracker = UsageTracker(vault)
    manager = SessionManager(config, vault, timeout_minutes=30, usage_tracker=tracker, core_server=create_server(config, recover=False))
    app = FastAPI()
    app.include_router(create_router(config, manager, tracker))
    return TestClient(app), vault, tracker


def chat(client, session_id="s1"):
    return client.post(
        "/v1/chat/completions",
        json={
            "model": "openai/fake",
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
            "ark": {"session_id": session_id},
        },
    )


def sse_events(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.split("\n\n"):
        name, data = None, None
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[len("event: "):]
            elif line.startswith("data: ") and line != "data: [DONE]":
                data = json.loads(line[len("data: "):])
        if name and data is not None:
            events.append((name, data))
    return events


def log_entries(vault: Path) -> list[dict]:
    path = vault / ".ark" / "agent-runs.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def budget_errors(response) -> list[dict]:
    return [d for name, d in sse_events(response.text) if name == "ark.error" and d.get("code") == "budget"]


def test_session_budget_exhausted_sends_ark_error_and_skips_model(tmp_path, fake_model):
    client, _, tracker = make_client(tmp_path, fake_model, "[budget.agent]\nsession_tokens = 100\ndaily_tokens = 100000\n")
    tracker.add_tokens("s1", 150)

    errors = budget_errors(chat(client))

    assert len(errors) == 1
    assert "session" in errors[0]["message"].lower()
    assert fake_model.requests == []


def test_daily_budget_exhausted_sends_ark_error_and_skips_model(tmp_path, fake_model):
    client, _, tracker = make_client(tmp_path, fake_model, "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 5000\n")
    tracker.add_tokens("another-session", 6000)

    errors = budget_errors(chat(client))

    assert len(errors) == 1
    assert "daily" in errors[0]["message"].lower()
    assert fake_model.requests == []


def test_unconfigured_budget_serves_the_model_call_and_still_records_usage(tmp_path, fake_model):
    # No [budget.agent] means unlimited since the follow-up batch: the spend is still
    # recorded, only the refusal gate is gone.
    client, _, tracker = make_client(tmp_path, fake_model, "")

    response = chat(client)

    assert response.status_code == 200
    assert len(fake_model.requests) == 1
    assert tracker.get_session_tokens("s1") > 0


def test_budget_checked_before_each_model_call(tmp_path, fake_model):
    client, _, _ = make_client(tmp_path, fake_model, "[budget.agent]\nsession_tokens = 100\ndaily_tokens = 100000\n")
    tool_call = {"id": "c1", "type": "function", "function": {"name": "mcp__ark-core__search", "arguments": '{"query": "x"}'}}
    fake_model.script = [
        {"tool_calls": [tool_call], "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}},
        {"content": "never reached"},
    ]

    errors = budget_errors(chat(client))

    assert len(errors) == 1
    assert "session" in errors[0]["message"].lower()
    assert len(fake_model.requests) == 1


def test_usage_recorded_in_agent_daily_file_separate_from_extract(tmp_path, fake_model):
    client, vault, tracker = make_client(tmp_path, fake_model, "[budget.agent]\nsession_tokens = 10000\ndaily_tokens = 100000\n")
    fake_model.script = [{"content": "ok", "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}]

    chat(client)

    daily = json.loads((vault / ".ark" / "agent-daily-usage.json").read_text(encoding="utf-8"))
    assert daily["tokens"] == 15
    assert tracker.get_session_tokens("s1") == 15
    assert not (vault / ".ark" / "extract-usage.json").exists()


def test_run_log_records_turn_and_tool_call_without_secrets(tmp_path, fake_model, monkeypatch):
    monkeypatch.setenv("MY_PROVIDER_API_KEY", SECRET)
    client, vault, _ = make_client(tmp_path, fake_model, "[budget.agent]\nsession_tokens = 10000\ndaily_tokens = 100000\n")
    tool_call = {
        "id": "c1",
        "type": "function",
        "function": {"name": "mcp__ark-core__search", "arguments": json.dumps({"query": f"find {SECRET}"})},
    }
    fake_model.script = [
        {"tool_calls": [tool_call], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}},
        {"content": "final answer text", "usage": {"prompt_tokens": 20, "completion_tokens": 7, "total_tokens": 27}},
    ]

    chat(client)

    raw = (vault / ".ark" / "agent-runs.jsonl").read_text(encoding="utf-8")
    assert SECRET not in raw
    assert "final answer text" not in raw

    entries = log_entries(vault)
    assert [e["type"] for e in entries] == ["turn_start", "tool_call", "turn_end"]
    tool = entries[1]
    assert tool["tool_name"] == "mcp__ark-core__search"
    assert tool["success"] is True
    assert tool["arguments"]["query"] == "find $MY_PROVIDER_API_KEY"
    assert entries[2]["input_tokens"] == 30
    assert entries[2]["output_tokens"] == 12


def test_run_log_records_budget_refusal(tmp_path, fake_model):
    client, vault, tracker = make_client(tmp_path, fake_model, "[budget.agent]\nsession_tokens = 100\ndaily_tokens = 100000\n")
    tracker.add_tokens("s1", 150)

    chat(client)

    entries = log_entries(vault)
    assert [e["type"] for e in entries] == ["turn_start", "turn_end"]
    assert "session" in entries[1]["error"].lower()
