"""FastAPI routes for OpenAI-compatible /v1 endpoints.

Every request/response payload lives in `ark_agent.contracts` (the single-source wire
contract); this module binds the routes and runs the SSE serialization exit, which
builds each `ark.*` frame through its contract model — an emitter's ad-hoc dictionary
cannot reach the panel without passing it.
"""

import json
import uuid
from typing import AsyncIterator, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse

from ark_agent.contracts import (
    ActionDecision,
    ArkExtensions,
    ChatCompletionRequest,
    InlineRewriteRequest,
    InlineRewriteResponse,
    JobListResponse,
    JobRecord,
    Message,
    Model,
    ModelCheckRequest,
    ModelCheckResponse,
    ModelsResponse,
    SessionDetailResponse,
    SessionEndResponse,
    SessionListResponse,
    SessionRenameResponse,
    SessionTitle,
    SteerRequest,
    SteerResponse,
    TurnFeedbackListResponse,
    TurnFeedbackRequest,
    TurnFeedbackResponse,
    ark_sse_frame,
)
from ark_agent.inline import RewriteRefused, rewrite as inline_rewrite_outcome
from ark_agent.jobs import read_record, read_records
from ark_agent.sessions import SessionManager
from ark_agent.turn_feedback import TurnFeedbackStore
from ark_agent.usage import UsageTracker
from ark_agent.v1_annotations import attach_annotation_routes
from ark_core import session_store
from ark_core.config import Config
from ark_core.probe import HINTS, probe_model
from ark_agent.routing import resolve_tier

__all__ = [
    "ActionDecision",
    "ArkExtensions",
    "ChatCompletionRequest",
    "InlineRewriteRequest",
    "InlineRewriteResponse",
    "JobListResponse",
    "JobRecord",
    "Message",
    "Model",
    "ModelCheckRequest",
    "ModelCheckResponse",
    "ModelsResponse",
    "SessionTitle",
    "SteerRequest",
    "TurnFeedbackRequest",
    "create_router",
    "sse_stream",
]

#: The budget scope an inline rewrite is charged to. 微伴写 has no conversation of its own —
#: that is the point of it — so its spend accumulates against one named scope instead of
#: disappearing or being charged to whichever session happened to be open. A configured
#: `[budget.agent] session_tokens` therefore still caps repeated rewrites.
INLINE_BUDGET_SCOPE = "inline-rewrite"


async def sse_stream(events: AsyncIterator[dict]) -> AsyncIterator[str]:
    """Render agent events as SSE. Budget checks and run logging happen inside the agent.

    `ark.*` frames are built through their contract models, so an event payload the
    emitters improvised cannot reach the panel. The catch-all reports the top-level
    stream exception as the one canonical `ark.error` shape (`code` / `message` /
    `category` / `turn_id?`) — the legacy `{error, category}` payload is gone."""
    try:
        async for event in events:
            if event["type"] == "chat.completion.chunk":
                yield f"data: {json.dumps(event['data'])}\n\n"
            elif event["type"].startswith("ark."):
                yield ark_sse_frame(event["type"], event["data"])

        yield "data: [DONE]\n\n"

    except Exception as e:
        yield ark_sse_frame(
            "ark.error", {"code": "server", "message": str(e), "category": "server"}
        )
        yield "data: [DONE]\n\n"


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
    async def check_models(body: ModelCheckRequest):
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

    @router.post("/creation/inline", response_model=InlineRewriteResponse)
    async def inline_rewrite(body: InlineRewriteRequest) -> InlineRewriteResponse:
        """Rewrite one selected passage, fast, with no conversation attached (微伴写).

        The whole governance story for this route is in `ark_agent.inline`: the `fast` tier
        with its transparent fallback to `chat`, the budget gate that refuses before the
        model is called, the `<think>` purge, and the metering. What matters here is what the
        route does *not* do — it does not reach the session manager, so no session record,
        no turn and no running buffer is created or touched by an inline rewrite.
        """
        try:
            outcome = await inline_rewrite_outcome(
                body,
                config=config,
                tracker=usage_tracker,
                session_id=INLINE_BUDGET_SCOPE,
            )
        except RewriteRefused as refusal:
            raise HTTPException(status_code=refusal.status, detail=refusal.message) from refusal
        return InlineRewriteResponse(
            rewritten=outcome.rewritten,
            model=outcome.model,
            fallback_from=outcome.fallback_from,
            usage=outcome.usage,
        )

    @router.post("/chat/completions")
    async def chat_completions(request_body: ChatCompletionRequest, raw_request: Request):
        """Handle chat completion requests (streaming only)."""
        if not config.chat_model:
            raise HTTPException(status_code=404, detail="No chat model configured")

        if not request_body.stream:
            raise HTTPException(status_code=400, detail="Only streaming is supported (stream: true)")

        # No [budget.agent] means unlimited: the usage tracker still records every call,
        # and explicitly configured limits keep enforcing as before.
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
            yield ark_sse_frame(
                "ark.session",
                {
                    "session_id": session_id,
                    "turn_id": turn_id,
                    "thread": request_body.ark.thread,
                },
            )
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

    @router.post("/sessions/{session_id}/steer", response_model=SteerResponse)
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
        return SteerResponse(session_id=session_id, status="queued", position=len(state.steer_queue))

    @router.post("/sessions/{session_id}/end", response_model=SessionEndResponse)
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

    @router.get("/sessions", response_model=SessionListResponse)
    async def list_sessions(limit: int = 20) -> dict:
        """Recent conversations in this vault, newest first."""
        return {"data": session_store.list_sessions(config.vault, limit)}

    @router.get("/sessions/{session_id}", response_model=SessionDetailResponse)
    async def get_session(session_id: str) -> dict:
        """One conversation, whole, so a client can render it again."""
        record = session_store.load(config.vault, session_id)
        if record is None:
            raise HTTPException(status_code=404, detail="session not found")
        return record

    @router.patch("/sessions/{session_id}", response_model=SessionRenameResponse)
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

    @router.post("/turns/{turn_id}/feedback", response_model=TurnFeedbackResponse)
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

    @router.get("/turns/feedback", response_model=TurnFeedbackListResponse)
    async def list_turn_feedback(
        limit: int = 20, rating: Literal["up", "down"] | None = None
    ) -> dict:
        """Recent turn feedback, newest first; `rating` filters, `limit` caps."""
        return {"data": feedback_store.list(limit=limit, rating=rating)}

    @router.get("/jobs", response_model=JobListResponse)
    async def list_jobs(
        limit: int = Query(100, ge=1, le=500),
    ) -> dict:
        """Every background job in this vault, newest first.

        Read straight from `.ark/jobs/*.json`, so what the panel shows and what the engine wrote
        cannot disagree, and a job left by a previous process is still listed. Read-only: there
        is no HTTP surface for submitting, rerunning or cancelling a job (ADR 0007) - a plugin
        does that through `ctx.jobs`.

        `limit` is a *count*, so it is bounded rather than trusted: `read_records(...)[:limit]`
        turns a negative value into "everything but the last N" (`-1` silently dropped the newest
        job, `-99` answered an empty list with a 200), which a caller would read as "this vault
        has no jobs". Outside 1..500 is a 422 instead of a quietly wrong list, and the ceiling
        keeps one poll from asking for an unbounded answer.
        """
        return {"data": read_records(config.vault)[:limit]}

    @router.get("/jobs/{job_id}", response_model=JobRecord)
    async def get_job(job_id: str) -> dict:
        """One background job record, or 404.

        `GET /v1/jobs` and this route are the only job surface, and they are on `/v1` only: per
        ADR 0005 the external `/mcp` tool table carries no job tool.
        """
        record = read_record(config.vault, job_id)
        if record is None:
            raise HTTPException(status_code=404, detail="job not found")
        return record

    # The review annotations of a note (or of the vault): HTTP only, never an external `/mcp`
    # tool (ADR 0005). `v1_annotations` owns the routes; this router owns the mount point, so a
    # new payload still has to pass the same single-source contract.
    attach_annotation_routes(router, config)

    return router
