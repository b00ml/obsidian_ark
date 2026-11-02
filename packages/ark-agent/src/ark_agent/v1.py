"""FastAPI routes for OpenAI-compatible /v1 endpoints."""

import json
import uuid
from typing import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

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


def create_router(config: Config, session_manager: SessionManager, usage_tracker: UsageTracker) -> APIRouter:
    """Create FastAPI router for /v1 endpoints."""
    router = APIRouter(prefix="/v1")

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

        # No [budget.agent]: refuse to call the model, same rule as M1 extraction
        if config.agent_session_tokens is None and config.agent_daily_tokens is None:
            raise HTTPException(status_code=403, detail="No agent budget configured")

        session_id = request_body.ark.session_id or str(uuid.uuid4())
        agent = await session_manager.get_or_create(session_id)
        messages = [{"role": msg.role, "content": msg.content} for msg in request_body.messages]

        async def event_stream() -> AsyncIterator[str]:
            """Stream SSE events. Budget checks and run logging happen inside the agent."""
            try:
                # Emit session event first
                yield f"event: ark.session\ndata: {json.dumps({'session_id': session_id})}\n\n"

                async for event in agent.run_turn(messages):
                    if event["type"] == "chat.completion.chunk":
                        yield f"data: {json.dumps(event['data'])}\n\n"
                    elif event["type"].startswith("ark."):
                        yield f"event: {event['type']}\ndata: {json.dumps(event['data'])}\n\n"

                yield "data: [DONE]\n\n"

            except Exception as e:
                error_data = {"error": str(e), "category": "server"}
                yield f"event: ark.error\ndata: {json.dumps(error_data)}\n\n"
                yield "data: [DONE]\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @router.post("/sessions/{session_id}/end")
    async def end_session(session_id: str) -> dict:
        """End a session and save checkpoint.

        Returns:
            dict with keys:
                - session_id
                - status: "saved" | "pending" | "skipped"
                - reason: Optional explanation for skipped/pending
                - extract_result: Extraction result from Core (if status != "skipped")
        """
        agent = await session_manager.get(session_id)
        if agent is None:
            raise HTTPException(status_code=404, detail="session not found")

        # Save checkpoint
        result = await agent.checkpoint()

        # Remove session from memory
        session_manager.remove(session_id)

        return {"session_id": session_id, **result}

    return router
