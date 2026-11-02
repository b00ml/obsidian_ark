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
            # Write run log entry for budget exceeded
            run_log.write_entry(
                session_id=session_id,
                input_tokens=0,
                output_tokens=0,
                budget_ok=False,
                error=reason,
            )
            raise HTTPException(status_code=429, detail=reason)

        # Get or create agent session
        agent = await session_manager.get_or_create(session_id)

        # Convert messages to dict format
        messages = [{"role": msg.role, "content": msg.content} for msg in request_body.messages]

        async def event_stream() -> AsyncIterator[str]:
            """Stream SSE events."""
            input_tokens = 0
            output_tokens = 0
            had_error = False
            error_message = None

            try:
                async for event in agent.run_turn(messages):
                    event_type = event["type"]

                    # Track usage from chunks
                    if event_type == "chat.completion.chunk":
                        chunk_data = event["data"]
                        if "usage" in chunk_data:
                            usage = chunk_data["usage"]
                            if "prompt_tokens" in usage:
                                input_tokens = usage["prompt_tokens"]
                            if "completion_tokens" in usage:
                                output_tokens = usage["completion_tokens"]

                        yield f"data: {json.dumps(chunk_data)}\n\n"

                    # Convert ark.* events to SSE format
                    elif event_type.startswith("ark."):
                        if event_type == "ark.error":
                            had_error = True
                            error_message = event["data"].get("error", "Unknown error")
                        yield f"event: {event_type}\ndata: {json.dumps(event['data'])}\n\n"

                # Send [DONE] marker
                yield "data: [DONE]\n\n"

            except Exception as e:
                had_error = True
                error_message = str(e)
                # Send error event
                error_event = {"type": "ark.error", "data": {"error": str(e), "category": "server"}}
                yield f"event: ark.error\ndata: {json.dumps(error_event['data'])}\n\n"
                yield "data: [DONE]\n\n"
            finally:
                # Write run log entry
                run_log.write_entry(
                    session_id=session_id,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    budget_ok=not had_error,
                    error=error_message,
                )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @router.get("/runs", response_model=RunsResponse)
    async def get_runs(session_id: str = Query(...)):
        """Get run log entries for a session."""
        entries = run_log.get_entries(session_id)
        return RunsResponse(runs=entries)

    return router
