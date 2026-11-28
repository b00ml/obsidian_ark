"""FastAPI routes for OpenAI-compatible /v1 endpoints."""

import json
import uuid
from typing import AsyncIterator, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from ark_agent.sessions import SessionManager
from ark_agent.turn_feedback import TurnFeedbackStore
from ark_agent.usage import UsageTracker
from ark_core import session_store
from ark_core.config import Config
from ark_core.probe import HINTS, probe_model
from ark_agent.routing import resolve_tier


async def sse_stream(events: AsyncIterator[dict]) -> AsyncIterator[str]:
    """Render agent events as SSE. Budget checks and run logging happen inside the agent."""
    try:
        async for event in events:
            if event["type"] == "chat.completion.chunk":
                yield f"data: {json.dumps(event['data'])}\n\n"
            elif event["type"].startswith("ark."):
                yield f"event: {event['type']}\ndata: {json.dumps(event['data'])}\n\n"

        yield "data: [DONE]\n\n"

    except Exception as e:
        error_data = {"error": str(e), "category": "server"}
        yield f"event: ark.error\ndata: {json.dumps(error_data)}\n\n"
        yield "data: [DONE]\n\n"


class Message(BaseModel):
    """Chat message."""

    role: str
    content: str


class ArkExtensions(BaseModel):
    """Ark-specific extensions in request body.

    `workbench` is the optional workbench focus (`active_note`, `attachments`). It is kept
    verbatim here and sanitized by the agent; any malformed sub-field is dropped there rather
    than answered with a 400, and it is never persisted.
    """

    session_id: str | None = None
    thread: str | None = None
    workbench: dict | None = None
    # Which model tier serves this turn (`ark_agent.routing`): `auto` is the
    # conversation model with nothing in front of it; an unconfigured `fast` /
    # `deep` falls back to chat and says so in the turn's trajectory.
    tier: Literal["auto", "fast", "chat", "deep"] = "auto"


class ChatCompletionRequest(BaseModel):
    """OpenAI chat completion request."""

    model: str
    messages: list[Message]
    stream: bool = False
    ark: ArkExtensions = Field(default_factory=ArkExtensions)


def blank_string_is_none(value: str | None) -> str | None:
    """The shared optional-text rule: whitespace-only means none.

    An untouched input box (or an untouched form field) behaves exactly like the field
    being absent — one body, used by the action decision's note and the turn feedback's
    free-text fields, so the two can never drift apart.
    """
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None


class ActionDecision(BaseModel):
    """Body of POST /v1/actions/<id>."""

    decision: Literal["approve", "reject"]
    # An optional note the user attached to the decision. Whitespace-only means none, so an
    # untouched input box behaves exactly like the old one-field request.
    reason: str | None = None

    @field_validator("reason")
    @classmethod
    def blank_reason_is_none(cls, value: str | None) -> str | None:
        return blank_string_is_none(value)


class SteerRequest(BaseModel):
    """Body of POST /v1/sessions/<id>/steer."""

    message: str


class TurnFeedbackRequest(BaseModel):
    """Body of POST /v1/turns/<turn_id>/feedback."""

    rating: Literal["up", "down"]
    # Optional context the user may attach. Whitespace-only means none, so an
    # untouched form behaves exactly like a bare rating.
    category: str | None = None
    reason: str | None = None
    session_id: str | None = None

    @field_validator("category", "reason")
    @classmethod
    def blank_is_none(cls, value: str | None) -> str | None:
        return blank_string_is_none(value)


class SessionTitle(BaseModel):
    """Body of PATCH /v1/sessions/<id>."""

    title: str


class ModelCheckRequest(BaseModel):
    """Body of POST /v1/models/check. Everything is optional: an empty body probes the
    model a chat request would use right now (`[model] chat`), `{model}` probes a candidate
    on the chat endpoint (or its own `api_base`), and `{tier}` probes what a request naming
    that tier would resolve to. Nothing is saved or changed by probing."""

    model: str | None = None
    api_base: str | None = None
    tier: Literal["auto", "fast", "chat", "deep"] | None = None


class ModelCheckResponse(BaseModel):
    """One probe's verdict: did the endpoint answer, how fast, and if not, why and what to do."""

    ok: bool
    model: str
    latency_ms: int
    category: Literal["ok", "auth", "not_found", "network", "rate_limit", "timeout", "upstream", "config"]
    message: str
    hint: str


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
    external_mcp_errors: dict[str, list[str]] = Field(default_factory=dict)
    # Extensions that are configured but not serving, by stable category. Without this they only
    # reached the service log, so a host had no way to tell why a collect tool was missing.
    extension_errors: dict[str, dict[str, str]] = Field(default_factory=dict)
    # The tiers a chat request may name (`ark` extension). `auto` and `chat` always serve; the
    # rest appear only when configured, so a panel can build its selector and degrade safely.
    tiers: list[str] = Field(default_factory=list)


def create_router(config: Config, session_manager: SessionManager, usage_tracker: UsageTracker) -> APIRouter:
    """Create FastAPI router for /v1 endpoints."""
    router = APIRouter(prefix="/v1")
    # The turn-feedback sidecar owns `<vault>/.ark/turn-feedback.jsonl` and nothing else:
    # the vault Git worktree and Core's `ark/feedback.jsonl` are never touched from here.
    feedback_store = TurnFeedbackStore(config.vault)

    @router.get("/models", response_model=ModelsResponse)
    async def list_models():
        """List available models, and which external MCP servers are not serving.

        Connections are held by the service, so this only reports their state: it never probes,
        which would make a diagnostics request change the thing it is diagnosing.
        """
        if not config.chat_model:
            raise HTTPException(status_code=404, detail="No chat model configured")

        tiers = ["auto", "chat"]
        if config.fast_model:
            tiers.append("fast")
        if config.deep_model:
            tiers.append("deep")
        return ModelsResponse(
            data=[Model(id=config.chat_model)],
            tiers=tiers,
            external_mcp_errors=session_manager.external_mcp.connection_errors,
            extension_errors=session_manager.core_server.extensions.failures(),
        )

    @router.post("/models/check", response_model=ModelCheckResponse)
    async def check_models(body: ModelCheckRequest) -> dict:
        """Probe one model's connectivity with a minimal live call (spec §6「保存前连通性探针」).

        The call is non-streaming, capped at `max_tokens=1` and a short timeout, and changes
        nothing. `model` wins over `tier` when both are given. An empty body with no
        `[model] chat` configured still answers — as a `config` verdict, not an error — so
        the panel can render the result instead of an HTTP failure. Error text is redacted
        (`ark_core.security.redact`): no response or log line echoes an API key.
        """
        if body.model:
            target_model, target_base = body.model, body.api_base or config.chat_api_base
        elif body.tier:
            route = resolve_tier(body.tier, config)
            target_model, target_base = route.model, route.api_base
        else:
            target_model, target_base = config.chat_model, config.chat_api_base
        if not target_model:
            return {
                "ok": False,
                "model": "",
                "latency_ms": 0,
                "category": "config",
                "message": "没有可探测的模型：请求未指定 model，ark.toml 也未配置 [model] chat。",
                "hint": HINTS["config"],
            }
        result = await probe_model(target_model, target_base)
        return result.as_dict()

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
        workbench = request_body.ark.workbench
        tier = request_body.ark.tier
        # Named here so the very first SSE event can carry it: the panel binds the reply
        # bubble to this id before any text of the turn exists. `run_turn` logs the turn
        # under exactly this id.
        turn_id = str(uuid.uuid4())

        async def event_stream_with_session() -> AsyncIterator[str]:
            """Emit session event first, then stream the turn."""
            yield f"event: ark.session\ndata: {json.dumps({'session_id': session_id, 'turn_id': turn_id})}\n\n"
            async for line in sse_stream(agent.run_turn(messages, turn_id=turn_id, tier=tier, workbench=workbench)):
                yield line

        return StreamingResponse(event_stream_with_session(), media_type="text/event-stream")

    @router.post("/actions/{action_id}")
    async def decide_action(action_id: str, body: ActionDecision):
        """Approve or reject a pending write and stream the rest of the turn.

        Unknown, already decided and expired ids are 409 with the reason. An optional `reason`
        rides with the decision: on reject it becomes the receipt the model reads, on approve it
        is appended to the tool's receipt - it never rewrites the approved arguments.
        """
        agent = session_manager.find_action_owner(action_id)
        if agent is None:
            raise HTTPException(status_code=409, detail="unknown action")
        pending, error = agent.claim_action(action_id, body.decision, body.reason)
        if pending is None:
            raise HTTPException(status_code=409, detail=error)
        return StreamingResponse(sse_stream(agent.resume(pending)), media_type="text/event-stream")

    @router.post("/sessions/{session_id}/steer")
    async def steer_session(session_id: str, body: SteerRequest):
        """Queue a user interjection for the session's active turn.

        The turn loop drains the queue after the current tool batch settles and before the next
        model request, so the message joins the conversation without cutting the stream. A session
        that is not in memory, or one whose turn has already closed, has nothing to steer - 409
        with the reason, so the client never believes an interjection was consumed when it was not.
        """
        message = body.message.strip()
        if not message:
            raise HTTPException(status_code=400, detail="steer message must not be empty")
        agent = await session_manager.get(session_id)
        state = agent.active_state if agent is not None else None
        if state is None or state.closed:
            raise HTTPException(status_code=409, detail="no active turn in this session")
        # A turn that closes between the check above and the append must not leave the
        # message queued unread, so the queue is re-checked right after the append: if the
        # turn closed in that window, the message is removed again and the request is
        # refused. The window is narrowed but not eliminated — whatever remains is shared
        # with the turn-close race itself (the close can land after this re-check, before
        # the queue is next drained), and the drain path owns that side.
        state.steer_queue.append(message)
        if state.closed:
            if message in state.steer_queue:
                state.steer_queue.remove(message)
            raise HTTPException(
                status_code=409,
                detail="the turn closed while the message was being queued; nothing was consumed",
            )
        return {"session_id": session_id, "status": "queued", "position": len(state.steer_queue)}

    @router.post("/sessions/{session_id}/end")
    async def end_session(session_id: str) -> dict:
        """End a session and save checkpoint.

        The session file stays: "end" means "this stretch of chatting is over", not "forget it".

        Returns:
            dict with keys:
                - session_id
                - status: "saved" | "pending" | "skipped"
                - reason: Optional explanation for skipped/pending
                - extract_result: Extraction result from Core (if status != "skipped")
        """
        agent = await session_manager.get(session_id)
        if agent is None:
            # Nothing is in memory, so there is nothing to checkpoint: the conversation was either
            # already ended or never opened in this process (a session picked from the list only
            # reaches memory on its next message). Its file stays and rehydrates on that message,
            # so a second "end" is a no-op rather than an error the panel has to show.
            if session_store.load(config.vault, session_id) is None:
                raise HTTPException(status_code=404, detail="session not found")
            return {
                "session_id": session_id,
                "status": "skipped",
                "reason": "session is not open in this process",
            }

        # Save checkpoint
        result = await agent.checkpoint()

        # Remove session from memory
        session_manager.remove(session_id)

        return {"session_id": session_id, **result}

    @router.get("/sessions")
    async def list_sessions(limit: int = 20) -> dict:
        """Recent conversations in this vault, newest first."""
        return {"data": session_store.list_sessions(config.vault, limit)}

    @router.get("/sessions/{session_id}")
    async def get_session(session_id: str) -> dict:
        """One conversation, whole, so a client can render it again."""
        record = session_store.load(config.vault, session_id)
        if record is None:
            raise HTTPException(status_code=404, detail="session not found")
        return record

    @router.patch("/sessions/{session_id}")
    async def rename_session(session_id: str, body: SessionTitle) -> dict:
        """Rename a conversation; a name the user chose is never overwritten by a later turn."""
        record = session_store.rename(config.vault, session_id, body.title)
        if record is None:
            raise HTTPException(status_code=404, detail="session not found")
        return {"session_id": session_id, "title": record["title"]}

    @router.delete("/sessions/{session_id}", status_code=204)
    async def delete_session(session_id: str) -> Response:
        """Forget a conversation. Its traces stay: they are the evidence, not the transcript."""
        if not session_store.delete(config.vault, session_id):
            raise HTTPException(status_code=404, detail="session not found")
        session_manager.remove(session_id)
        return Response(status_code=204)

    @router.post("/turns/{turn_id}/feedback")
    async def post_turn_feedback(turn_id: str, body: TurnFeedbackRequest) -> dict:
        """Record one rating on a finished turn in the local sidecar log.

        Writes `<vault>/.ark/turn-feedback.jsonl` and nothing else: the vault Git worktree
        is not touched, and Core's long-term-memory log `ark/feedback.jsonl` stays strictly
        separate. The record names the turn's trace file under `.ark/traces/` when one
        exists, so a later promotion can find the trajectory.
        """
        return feedback_store.record(
            turn_id=turn_id,
            rating=body.rating,
            category=body.category,
            reason=body.reason,
            session_id=body.session_id,
        )

    @router.get("/turns/feedback")
    async def list_turn_feedback(
        limit: int = 20, rating: Literal["up", "down"] | None = None
    ) -> dict:
        """Recent turn feedback, newest first; `rating` filters, `limit` caps."""
        return {"data": feedback_store.list(limit=limit, rating=rating)}

    return router
