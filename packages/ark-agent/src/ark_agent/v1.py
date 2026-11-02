"""FastAPI routes for OpenAI-compatible /v1 endpoints."""

import json
import uuid
from typing import AsyncIterator

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ark_agent.run_log import RunLog
from ark_agent.sessions import SessionManager
from ark_agent.usage import UsageTracker
from ark_core.config import Config


class Message(BaseModel):
    """Chat message."""

    role: str
    content: str


class ArkExtensions(BaseModel):
    """Ark-specific extensions in request body."""

    session_id: str | None = None
    thread: str | None = None


class ChatCompletionRequest(BaseModel):
    """OpenAI chat completion request."""

    model: str
    messages: list[Message]
    stream: bool = False
    ark: ArkExtensions = Field(default_factory=ArkExtensions)


class Model(BaseModel):
    """Model list entry."""

    id: str
    object: str = "model"
    created: int = 0
    owned_by: str = "ark"


class ModelsResponse(BaseModel):
    """Models list response."""

    object: str = "list"
    data: list[Model]


class RunsResponse(BaseModel):
    """Runs list response."""

    runs: list[dict]


def create_router(config: Config, session_manager: SessionManager, usage_tracker: UsageTracker) -> APIRouter:
    """Create FastAPI router for /v1 endpoints."""
    router = APIRouter(prefix="/v1")
    run_log = RunLog(config.vault)

    @router.get("/models", response_model=ModelsResponse)
    async def list_models():
        """List available models."""
        if not config.chat_model:
            raise HTTPException(status_code=404, detail="No chat model configured")

        return ModelsResponse(data=[Model(id=config.chat_model)])

    @router.post("/chat/completions")
    async def chat_completions(request_body: ChatCompletionRequest, raw_request: Request):
        """Handle chat completion requests (streaming only)."""
        if not config.chat_model:
            raise HTTPException(status_code=404, detail="No chat model configured")

        if not request_body.stream:
            raise HTTPException(status_code=400, detail="Only streaming is supported (stream: true)")

        # Check budget
        if config.agent_session_tokens is None and config.agent_daily_tokens is None:
            raise HTTPException(status_code=403, detail="No agent budget configured")

        # Generate or use provided session ID
        session_id = request_body.ark.session_id or str(uuid.uuid4())

        # Check budget before starting
        allowed, reason = usage_tracker.check_budget(
            session_id, config.agent_session_tokens, config.agent_daily_tokens
        )
        if not allowed:
            raise HTTPException(status_code=429, detail=reason)

        # Get or create agent session
        agent = await session_manager.get_or_create(session_id)

        # Convert messages to dict format
        messages = [{"role": msg.role, "content": msg.content} for msg in request_body.messages]

        async def event_stream() -> AsyncIterator[str]:
            """Stream SSE events."""
            try:
                async for event in agent.run_turn(messages):
                    event_type = event["type"]

                    # Pass through chat.completion.chunk events as-is
                    if event_type == "chat.completion.chunk":
                        yield f"data: {json.dumps(event['data'])}\n\n"

                    # Convert ark.* events to SSE format
                    elif event_type.startswith("ark."):
                        yield f"event: {event_type}\ndata: {json.dumps(event['data'])}\n\n"

                # Send [DONE] marker
                yield "data: [DONE]\n\n"

            except Exception as e:
                # Send error event
                error_event = {"type": "ark.error", "data": {"error": str(e), "category": "server"}}
                yield f"event: ark.error\ndata: {json.dumps(error_event['data'])}\n\n"
                yield "data: [DONE]\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @router.get("/runs", response_model=RunsResponse)
    async def get_runs(session_id: str = Query(...)):
        """Get run log entries for a session."""
        entries = run_log.get_entries(session_id)
        return RunsResponse(runs=entries)

    return router
