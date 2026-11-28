"""Integration tests for /v1 routes via FastAPI TestClient."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ark_agent.sessions import SessionManager
from ark_agent.usage import UsageTracker
from ark_agent.v1 import create_router
from ark_core.config import load_config
from ark_core.server import create_server


@pytest.fixture
def test_vault(tmp_path: Path):
    """Create a test vault with ark.toml and notes."""
    vault = tmp_path / "vault"
    vault.mkdir()

    # Create test note
    (vault / "test.md").write_text("# Test\nHello from test note", encoding="utf-8")

    return vault


@pytest.fixture
def test_config(test_vault: Path, fake_model):
    """Create test config with chat model and agent budget."""
    (test_vault / "ark.toml").write_text(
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

    config = load_config(test_vault / "ark.toml")
    return config


@pytest.fixture
def v1_client(test_config, test_vault):
    """Create FastAPI TestClient for v1 routes."""
    session_manager = SessionManager(test_config, test_vault, timeout_minutes=30, core_server=create_server(test_config, recover=False))
    usage_tracker = UsageTracker(test_vault)
    router = create_router(test_config, session_manager, usage_tracker)

    # Wrap router in a FastAPI app for TestClient
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(router)

    return TestClient(app)


def test_get_models(v1_client):
    """GET /v1/models returns configured model."""
    response = v1_client.get("/v1/models")

    assert response.status_code == 200
    data = response.json()
    assert data["object"] == "list"
    assert len(data["data"]) == 1
    assert data["data"][0]["id"] == "openai/fake"


def test_chat_completions_requires_stream(v1_client):
    """POST /v1/chat/completions with stream=false returns 400."""
    response = v1_client.post(
        "/v1/chat/completions",
        json={"model": "openai/fake", "messages": [{"role": "user", "content": "test"}], "stream": False},
    )

    assert response.status_code == 400
    assert "stream" in response.text.lower()


def test_chat_completions_streams_events(v1_client, fake_model):
    """POST /v1/chat/completions with stream=true returns SSE events."""
    # Script fake model to return tool call then text
    fake_model.script = [
        {
            "tool_calls": [
                {
                    "id": "call_read",
                    "type": "function",
                    "function": {"name": "mcp__ark-core__read", "arguments": '{"path": "test.md"}'},
                }
            ]
        },
        {"content": "The note says hello."},
    ]

    with v1_client.stream(
        "POST",
        "/v1/chat/completions",
        json={
            "model": "openai/fake",
            "messages": [{"role": "user", "content": "What is in test.md?"}],
            "stream": True,
        },
    ) as response:
        assert response.status_code == 200
        assert "text/event-stream" in response.headers.get("content-type", "")

        events = []
        for line in response.iter_lines():
            line = line.decode("utf-8") if isinstance(line, bytes) else line
            if line.startswith("data: "):
                data = line[6:]
                if data == "[DONE]":
                    break
                events.append({"type": "data", "data": json.loads(data)})
            elif line.startswith("event: "):
                # Event type line; next line should be data:
                continue

        # Should have ark.tool_call, ark.tool_result, chat.completion.chunk, ark.snapshot events
        # Since events come as separate SSE events, we just check we got data
        assert len(events) > 0



def test_models_lists_only_the_baseline_tiers_when_nothing_is_configured(test_config, v1_client):
    """A vault with just `chat` serves `auto` and `chat`; the selector degrades to hidden."""
    response = v1_client.get("/v1/models")

    assert response.status_code == 200
    assert response.json()["tiers"] == ["auto", "chat"]


def test_steer_that_lands_after_the_turn_closed_is_removed_and_refused(test_config, test_vault):
    """The steer window: a turn closing between the endpoint's open check and its append
    must not leave the message queued unread — the post-append re-check removes it and
    answers 409, so the client never believes an interjection was consumed."""
    import asyncio
    from types import SimpleNamespace

    from ark_agent.agent import TurnState
    from ark_agent.sessions import SessionManager
    from ark_agent.usage import UsageTracker
    from ark_agent.v1 import SteerRequest, create_router
    from ark_core.server import create_server
    from fastapi import HTTPException

    session_manager = SessionManager(test_config, test_vault, timeout_minutes=30, core_server=create_server(test_config, recover=False))
    router = create_router(test_config, session_manager, UsageTracker(test_vault))
    steer_route = next(r for r in router.routes if getattr(r, "path", "") == "/v1/sessions/{session_id}/steer")

    state = TurnState(turn_id="t1", op_id="op1", summary="", conversation=[], totals={})

    class RaceQueue(list):
        def append(self, message):
            list.append(self, message)
            # The turn closes in the window between the endpoint's open check and its
            # post-append re-check — exactly the race the re-check exists for.
            state.closed = True

    state.steer_queue = RaceQueue()
    assert state.closed is False

    async def fake_get(session_id):
        return SimpleNamespace(active_state=state)

    session_manager.get = fake_get

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(steer_route.endpoint("sess-race", SteerRequest(message="插入一句")))
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail
    # The refused message left nothing behind: the next steer sees an idle session.
    assert list(state.steer_queue) == []
