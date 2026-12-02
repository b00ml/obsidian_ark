"""The single-source wire contract for everything `/v1/*` and every `ark.*` SSE event.

One module owns every payload the service puts on the wire: the REST request/response
models the routes bind (`v1` imports them from here), and the ten `ark.*` SSE event
payload models the serialization exit validates against (`ark_sse_frame`). A payload the
emitters improvise that no model accepts cannot leave the process — a field added in
`agent.py` without a matching contract field fails the frame, and the committed schema
snapshot (`contract.schema.json`, exported by `ark_agent.contract_snapshot`) fails the
byte-equality test until it is re-exported.

Two alignment rules keep the models honest about what is actually emitted:

- `ark.error` is the unified canonical `{code, message, category?, turn_id?}` — the
  legacy heterogeneous `{error, category}` shape the top-level stream exception used to
  emit is gone, and the turn's business errors (budget / model / unknown write) speak
  the same shape.
- `ark.failover` matches the payload the failover chain actually records
  (`failed_model` / `category` / `detail` / `next_model` / `at`) — not the idealized
  `{from_model, to_model, reason, attempt}` shape that never was on the wire.

Event payload models forbid unknown fields: the models are the gate, not a passive
description, so an unexpected key on any `ark.*` frame is a validation error at the exit,
not a silent pass-through to the panel.
"""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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


# ---------------------------------------------------------------------- shared enums


class ToolState(StrEnum):
    """A tool call's terminal state: `ok` is what the panel colours and counts, `failed`
    a proved failure, `not_run` a call answered from an earlier receipt or refused before
    running, `indeterminate` a result nobody can vouch for."""

    OK = "ok"
    FAILED = "failed"
    NOT_RUN = "not_run"
    INDETERMINATE = "indeterminate"


class ModelTier(StrEnum):
    """The tiers a chat request may name (`ark_agent.routing`). `auto` and `chat` are the
    conversation model with nothing in front of it; `fast` / `deep` serve when configured."""

    AUTO = "auto"
    FAST = "fast"
    CHAT = "chat"
    DEEP = "deep"


class PlanStepStatus(StrEnum):
    """One working-plan step's state; `ark_plan` writes the checklist the panel renders."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    SKIPPED = "skipped"


class ProbeCategory(StrEnum):
    """What a `/v1/models/check` probe names as its verdict (`ark_core.probe`)."""

    OK = "ok"
    AUTH = "auth"
    NOT_FOUND = "not_found"
    NETWORK = "network"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    UPSTREAM = "upstream"
    CONFIG = "config"


class FailoverCategory(StrEnum):
    """Why one failover candidate was skipped: the probe categories a failed call
    classifies under, plus `empty` (the stream ended politely saying nothing)."""

    OK = "ok"
    AUTH = "auth"
    NOT_FOUND = "not_found"
    NETWORK = "network"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    UPSTREAM = "upstream"
    CONFIG = "config"
    EMPTY = "empty"


class ErrorCategory(StrEnum):
    """Which layer an `ark.error` came from: the stream's own catch-all (`server`), a
    failed model step (`model`), or a tool result nobody can vouch for (`tool`)."""

    SERVER = "server"
    MODEL = "model"
    TOOL = "tool"


class AnnotationScope(StrEnum):
    """What a review remark attaches to: one selected passage, or the whole note."""

    SELECTION = "selection"
    PAGE = "page"


class AnnotationTag(StrEnum):
    """The five intents a review remark may carry. `delete` is the one-click one: choosing it
    with no comment stores its canonical instruction instead of demanding typing."""

    DELETE = "delete"
    REWRITE = "rewrite"
    EXPAND = "expand"
    VERIFY = "verify"
    IDEA = "idea"


class AnnotationStatus(StrEnum):
    """Whether the remark still waits for a revision (`open`) or has been settled."""

    OPEN = "open"
    RESOLVED = "resolved"


# ---------------------------------------------------------------------- /v1 REST requests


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
    tier: ModelTier = ModelTier.AUTO


class ChatCompletionRequest(BaseModel):
    """OpenAI chat completion request."""

    model: str
    messages: list[Message]
    stream: bool = False
    ark: ArkExtensions = Field(default_factory=ArkExtensions)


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
    tier: ModelTier | None = None


# ---------------------------------------------------------------------- annotations


class AnnotationAnchor(BaseModel):
    """Where a selection annotation pointed when it was written.

    Four redundant facts, so the passage can be found again after the note is hand-edited:
    the passage itself (`exact`), 32 characters of context on each side, the nearest
    heading above it, and the line range it occupied then. `base_hash` is the note's
    content hash at that moment — when it still matches, the line range is simply true.
    """

    exact: str
    prefix: str = ""
    suffix: str = ""
    heading: str | None = None
    line_hint: list[int]
    base_hash: str = ""


class AnnotationCreateRequest(BaseModel):
    """Body of POST /v1/annotations: one review remark on one note.

    `anchor` is required for `scope="selection"` and must be absent for `scope="page"`.
    A blank `comment` is only acceptable with `tag="delete"`, which then stores its
    canonical one-click instruction.
    """

    path: str
    scope: AnnotationScope = AnnotationScope.SELECTION
    tag: AnnotationTag = AnnotationTag.IDEA
    anchor: AnnotationAnchor | None = None
    comment: str | None = None

    @field_validator("comment")
    @classmethod
    def blank_comment_is_none(cls, value: str | None) -> str | None:
        return blank_string_is_none(value)

    @model_validator(mode="after")
    def anchor_matches_scope(self) -> AnnotationCreateRequest:
        """A selection remark points at a passage; a page remark is about the whole note.

        Refusing the mismatch here keeps the wire contract the only place the rule lives, so
        the route body never has to re-check what a stored file must satisfy anyway.
        """
        if self.scope is AnnotationScope.SELECTION and self.anchor is None:
            raise ValueError("anchor is required for scope='selection'")
        if self.scope is AnnotationScope.PAGE and self.anchor is not None:
            raise ValueError("anchor must be absent for scope='page'")
        if not self.comment and self.tag is not AnnotationTag.DELETE:
            raise ValueError("comment must not be empty unless tag='delete'")
        return self


class AnnotationItem(BaseModel):
    """One stored annotation as the panel consumes it.

    The stored fields are `id`/`scope`/`tag`/`status`/`anchor`/`comment`/`created_at`/
    `updated_at` plus the optional resolution fields; `note_path`, `line_range` and
    `drifted` are computed for this response from the note as it is now, so a host never
    has to re-derive anchoring from the file.
    """

    model_config = ConfigDict(extra="ignore")

    id: str
    note_path: str
    scope: AnnotationScope
    tag: AnnotationTag
    status: AnnotationStatus
    anchor: AnnotationAnchor | None = None
    comment: str
    created_at: str
    updated_at: str
    resolved_at: str | None = None
    resolved_commit: str | None = None
    agent_note: str | None = None
    #: The 1-based inclusive lines the passage occupies right now. A drifted remark still has
    #: one — its section's heading, or line 1 — because `定位` always needs somewhere to go.
    line_range: list[int] | None = None
    #: True when the passage itself is gone and the range fell back to its section (or the top
    #: of the note). The panel shows `原文已变动` and the revision turn treats it as context,
    #: never as the sentence to edit.
    drifted: bool = False


class AnnotationListResponse(BaseModel):
    """GET /v1/annotations: the filtered remarks, plus what the panel needs beside them.

    `path`/`content_hash` describe the one note asked for and are null for a vault-wide
    list. `open_counts` is every note's unresolved count under the same scope, so the tab
    badge and the filter tallies never need a second request.
    """

    model_config = ConfigDict(extra="ignore")

    note_path: str | None = None
    content_hash: str | None = None
    annotations: list[AnnotationItem]
    open_counts: dict[str, int]


class AnnotationMigrateRequest(BaseModel):
    """Body of POST /v1/annotations/migrate: the host renamed a note, follow it.

    Both paths are vault-relative. Neither note has to exist at call time — the host renames
    the file first and tells the server afterwards — so this is a plain "carry whatever the
    old path holds to the new one", not a lookup that could 404 on a note that just moved.
    """

    from_path: str
    to_path: str

    @field_validator("from_path", "to_path")
    @classmethod
    def path_is_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("a path must not be empty")
        return cleaned


class AnnotationMigrateResponse(BaseModel):
    """POST /v1/annotations/migrate: what moved, in the paths the caller used.

    `moved` is the number of annotations carried over, and is 0 when the old path held none —
    a host may call this after every rename without first asking whether it needs to.
    """

    from_path: str
    to_path: str
    moved: int


class AnnotationFilter(StrEnum):
    """The status a list or an export is narrowed to. `all` is a query value, never stored:
    a status is `open` or `resolved`, and asking for `all` is asking for both."""

    OPEN = "open"
    RESOLVED = "resolved"
    ALL = "all"


class AnnotationUpdateRequest(BaseModel):
    """Body of PATCH /v1/annotations/<id>: the three things a reviewer changes.

    Every field is optional and an omitted one means "leave it alone" — the panel sends only
    what the user actually changed. Whitespace-only `comment` follows the shared
    `blank_string_is_none` rule, so an emptied input box behaves like an untouched one instead
    of blanking a stored remark. `anchor` is deliberately absent: it is what the editor captured
    at selection time, so it moves with a re-anchoring flow, never with a typed body.
    """

    path: str
    comment: str | None = None
    tag: AnnotationTag | None = None
    status: AnnotationStatus | None = None

    @field_validator("comment")
    @classmethod
    def blank_comment_is_none(cls, value: str | None) -> str | None:
        return blank_string_is_none(value)


class AnnotationDeleteRequest(BaseModel):
    """Body of DELETE /v1/annotations/<id> — which note the remark belongs to.

    A path in a body rather than in the URL: only `annotation_id` addresses the record, and an
    annotation id is unique per note, not per vault, so the note has to travel with it.
    `DELETE` carries a body on purpose (the client library supports it), because the alternative
    — a path query string — would have to be re-encoded by every host.
    """

    path: str


class AnnotationClearResolvedRequest(BaseModel):
    """Body of POST /v1/annotations/clear-resolved: which note's settled remarks to prune."""

    path: str


class AnnotationClearResolvedResponse(BaseModel):
    """How many settled remarks the prune removed, so the panel can say what happened."""

    note_path: str
    removed: int


class AnnotationDeleteResponse(BaseModel):
    """What a single delete left behind.

    `file_removed` is the observable consequence of the storage rule — the note's annotation
    file is gone once its last remark goes — and `open_remaining` is the number the tab badge
    needs, so the host does not have to re-list to know whether it is finished.
    """

    note_path: str
    annotation_id: str
    file_removed: bool
    open_remaining: int


class AnnotationExportResponse(BaseModel):
    """GET /v1/annotations/export: the canonical review sheet as text, for `复制`.

    The text is assembled once, in `ark_core.annotations.export_markdown`: a host that pasted
    its own template would produce a second dialect of the same instructions.
    """

    note_path: str
    status: AnnotationFilter
    count: int
    markdown: str

# ---------------------------------------------------------------------- inline rewriting


class InlineRewriteAction(StrEnum):
    """The rewrite a `快捷润色` request asks for (`/v1/creation/inline`).

    The three presets are fixed asks the dialog offers as buttons; `custom` carries the
    user's own one-line instruction and is meaningless without one, which the request model
    below refuses before any model call.
    """

    CONCISE = "concise"
    POLISH = "polish"
    EXPAND = "expand"
    CUSTOM = "custom"


class InlineRewriteRequest(BaseModel):
    """Body of POST /v1/creation/inline: one selected passage and how to rewrite it.

    `text` is the passage itself — the only thing being rewritten; `context_before` /
    `context_after` are reference only, so the model can match tone without touching them.
    Both contexts are capped by the route (see `ark_agent.inline`) rather than silently
    truncated here: this model accepts what the caller meant and the route decides what the
    prompt can carry. `note_path` is a hint for the prompt, never a file the route reads.

    Two refusals happen at validation, i.e. before the route body runs and therefore before
    any model call: a blank `text`, and `action="custom"` with no `instruction`. Both are
    422s, which is what the panel shows as an unusable request rather than a failed rewrite.
    """

    text: str
    action: InlineRewriteAction
    instruction: str | None = None
    context_before: str | None = None
    context_after: str | None = None
    note_path: str | None = None

    @field_validator("instruction", "context_before", "context_after", "note_path")
    @classmethod
    def blank_is_none(cls, value: str | None) -> str | None:
        return blank_string_is_none(value)

    @field_validator("text")
    @classmethod
    def text_must_say_something(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be empty")
        return value

    @model_validator(mode="after")
    def custom_needs_an_instruction(self) -> "InlineRewriteRequest":
        if self.action == InlineRewriteAction.CUSTOM and not self.instruction:
            raise ValueError("action 'custom' requires a non-empty instruction")
        return self


# ---------------------------------------------------------------------- /v1 REST responses


class ModelCheckResponse(BaseModel):
    """One probe's verdict: did the endpoint answer, how fast, and if not, why and what to do."""

    ok: bool
    model: str
    latency_ms: int
    category: ProbeCategory
    message: str
    hint: str


class InlineRewriteUsage(BaseModel):
    """What one rewrite cost, as upstream reported it.

    `total` is the number the spend is actually metered under, so a panel never has to
    re-derive it from the two halves (and can never derive it differently).
    """

    prompt: int = 0
    completion: int = 0
    total: int = 0


class InlineRewriteResponse(BaseModel):
    """POST /v1/creation/inline: the suggestion, and what served it.

    `model` is the model that actually answered (the fast tier, or the conversation model
    when the fast tier is unconfigured); `fallback_from` names the tier that was asked for
    and could not serve, so "this came from the chat model" is never guessed from the model
    name. `usage` is omitted when upstream reported none.
    """

    rewritten: str
    model: str
    fallback_from: ModelTier | None = None
    usage: InlineRewriteUsage | None = None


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


class SteerResponse(BaseModel):
    """POST /v1/sessions/<id>/steer: the interjection joined the active turn's queue."""

    session_id: str
    status: Literal["queued"]
    position: int


class SessionTotals(BaseModel):
    """A session file's cumulative spend and turn count."""

    turns: int = 0
    input: int = 0
    output: int = 0


class SessionSummary(BaseModel):
    """One row of GET /v1/sessions: what the list needs, without the turns."""

    model_config = ConfigDict(extra="ignore")

    session_id: str = ""
    title: str = ""
    updated_at: str = ""
    turns: int = 0
    tokens: int = 0


class SessionListResponse(BaseModel):
    """GET /v1/sessions: recent conversations in this vault, newest first."""

    model_config = ConfigDict(extra="ignore")

    data: list[SessionSummary]


class SessionDetailResponse(BaseModel):
    """GET /v1/sessions/<id>: one conversation, whole, so a client can render it again.

    `turns` stays a list of stored turn objects (read leniently: the session file is
    written by whatever `session_store` recorded at the time), while the envelope keys
    the list and the rename path rely on are typed here."""

    model_config = ConfigDict(extra="ignore")

    session_id: str = ""
    title: str = ""
    title_source: str = "auto"
    created_at: str = ""
    updated_at: str = ""
    turns: list[dict[str, Any]] = Field(default_factory=list)
    totals: SessionTotals | None = None


class SessionRenameResponse(BaseModel):
    """PATCH /v1/sessions/<id>: the conversation now carries the name the user chose."""

    session_id: str
    title: str


class SessionEndResponse(BaseModel):
    """POST /v1/sessions/<id>/end: what the checkpoint did, or why it did not.

    `status` is `saved` / `pending` / `skipped`; the Core-reported fields (`thread`,
    `rev`, `pending_id`, `commit`, `extract_result`) ride along when something saved."""

    session_id: str
    status: str
    reason: str | None = None
    thread: str | None = None
    rev: str | None = None
    pending_id: str | None = None
    commit: str | None = None
    extract_result: Any | None = None


class TurnFeedbackResponse(BaseModel):
    """One stored turn rating: what POST /v1/turns/<id>/feedback records and the list
    returns. `trace_path` names the turn's trajectory file when one exists, so a later
    promotion can find it."""

    model_config = ConfigDict(extra="ignore")

    turn_id: str
    rating: str
    category: str | None = None
    reason: str | None = None
    session_id: str | None = None
    recorded_at: str = ""
    trace_path: str | None = None


class TurnFeedbackListResponse(BaseModel):
    """GET /v1/turns/feedback: recent turn feedback, newest first."""

    model_config = ConfigDict(extra="ignore")

    data: list[TurnFeedbackResponse]


class JobRecord(BaseModel):
    """One background job, as `.ark/jobs/<id>.json` records it (ADR 0007).

    Exactly the sixteen fields the record carries, and no others: this model is the record's
    wire shape, so a field added to the engine without a matching field here (or the reverse)
    is a contract change and fails both the OpenAPI snapshot and the byte comparison. `status`
    is `queued` / `running` / `succeeded` / `failed` / `interrupted` - the last one meaning the
    process running it died, so the run is gone but its input can be submitted again. `commit`
    is the single snapshot the whole run's writes landed as; `result` is the submitter's own
    structured slot, null until a finish callback fills it; `exclude_tools` and `allow_tools`
    are what the submitter narrowed the job's tool table with - a deny-list and an allow-list
    respectively - kept on the record because `rerun` rebuilds the job from here and a retry
    must offer exactly the tools the original did. `allow_tools` is null for an ordinary job,
    which is not the same as an empty list: null means "no allow-list", `[]` means "nothing".
    """

    model_config = ConfigDict(extra="ignore")

    id: str
    plugin: str
    kind: str
    input: Any = None
    exclude_tools: list[str] = Field(default_factory=list)
    allow_tools: list[str] | None = None
    status: str
    created_at: str = ""
    started_at: str | None = None
    ended_at: str | None = None
    result_text: str = ""
    result: Any | None = None
    error: str | None = None
    commit: str | None = None
    usage: dict[str, int] = Field(default_factory=dict)
    session_id: str = ""


class JobListResponse(BaseModel):
    """GET /v1/jobs: every job in this vault, newest first - read straight from disk."""

    model_config = ConfigDict(extra="ignore")

    data: list[JobRecord]


class JobRerunResponse(BaseModel):
    """`POST /v1/plugins/<name>/jobs/<id>/rerun`: the id of the new job.

    A rerun is a new run - a new id, the same `input`, the original record unchanged - so this
    answers with the one thing the caller needs and nothing it could misread as an in-place
    state change.
    """

    model_config = ConfigDict(extra="ignore")

    id: str


# ---------------------------------------------------------------------- ark.* SSE event payloads


class _Strict(BaseModel):
    """An `ark.*` frame: unknown fields refuse to pass the exit."""

    model_config = ConfigDict(extra="forbid")


class SessionEvent(_Strict):
    """`ark.session`: binds the reply bubble to the turn before any text of it exists."""

    session_id: str
    turn_id: str
    thread: str | None = None


class ToolCallEvent(_Strict):
    """`ark.tool_call`: one call the model asked for, arguments as parsed."""

    call_id: str
    tool: str
    arguments: dict[str, Any]


class ToolResultEvent(_Strict):
    """`ark.tool_result`: one settled call. `ok` is what the panel colours and counts;
    `state` is the finer distinction (an unknown result is neither a success nor a proved
    failure); `duration_ms` is the wall time the call spent."""

    tool: str
    call_id: str
    ok: bool
    state: ToolState | None = None
    result: str
    duration_ms: int | None = None


class PendingActionEvent(_Strict):
    """`ark.pending_action`: a write waiting for the user's decision. `summary` is the
    sentence the confirmation card leads with; the raw arguments stay folded."""

    action_id: str
    tool: str
    turn_id: str | None = None
    arguments: dict[str, Any] | None = None
    summary: str | None = None


class SteerEvent(_Strict):
    """`ark.steer`: a user interjection the active turn consumed."""

    message: str
    turn_id: str | None = None


class StepUsage(_Strict):
    """Tokens one model step spent, as upstream reported them."""

    prompt: int
    completion: int


class TurnTotals(_Strict):
    """The whole turn's spend, on snapshots that close the turn."""

    input: int
    output: int


class SnapshotEvent(_Strict):
    """`ark.snapshot`: what the turn has settled so far.

    Mid-turn snapshots carry `step` / `duration_ms` / `usage`; the turn's final snapshot
    (the one with a vault commit behind it) carries `commit` / `files` and the whole
    turn's `totals`. The optional fields cover both shapes with one model."""

    commit: str | None = None
    files: int | None = None
    step: int | None = None
    session_id: str | None = None
    turn_id: str | None = None
    duration_ms: int | None = None
    usage: StepUsage | None = None
    totals: TurnTotals | None = None


class ArkErrorEvent(_Strict):
    """`ark.error`, the one canonical shape for every failure on the stream: turn
    business errors (budget / model / unknown write) and the top-level stream
    exception's catch-all alike. `turn_id` rides along when the error happened inside
    one; the legacy `{error, category}` payload is not part of this contract."""

    code: str
    message: str
    category: ErrorCategory | None = None
    turn_id: str | None = None


class NoteReference(_Strict):
    """One note a settled read-only receipt named; a field with nothing to say is left
    out, not filled in."""

    path: str
    title: str | None = None
    section: str | None = None


class ReferencesEvent(_Strict):
    """`ark.references`: the paths this turn touched and has not reported before — the
    client accumulates the rest."""

    references: list[NoteReference]


class PlanStep(_Strict):
    """One step of the working plan the model maintains with `ark_plan`."""

    title: str
    status: PlanStepStatus
    anchor: str | None = None


class PlanEvent(_Strict):
    """`ark.plan`: the whole checklist after this update; an empty list clears it."""

    steps: list[PlanStep]


class FailoverEvent(_Strict):
    """`ark.failover`: one pre-first-delta switch to the next candidate in
    `[primary, *fallbacks]`. The fields are exactly what the failover chain records —
    `failed_model`, why (`category`), the redacted `detail`, the candidate taking over
    (`next_model`) and the UTC instant (`at`)."""

    failed_model: str
    category: FailoverCategory
    detail: str
    next_model: str | None = None
    at: str


#: The authoritative event registry: every `ark.*` type the service may put on the wire
#: and the payload model that must accept it. The serialization exit refuses an
#: `ark.*` type that is not registered here.
ARK_EVENT_MODELS: dict[str, type[BaseModel]] = {
    "ark.session": SessionEvent,
    "ark.tool_call": ToolCallEvent,
    "ark.tool_result": ToolResultEvent,
    "ark.pending_action": PendingActionEvent,
    "ark.steer": SteerEvent,
    "ark.snapshot": SnapshotEvent,
    "ark.error": ArkErrorEvent,
    "ark.references": ReferencesEvent,
    "ark.plan": PlanEvent,
    "ark.failover": FailoverEvent,
}


def validate_ark_payload(event_type: str, data: dict) -> dict:
    """Validate one `ark.*` payload against its contract model and return the model's
    own dict — the only shapes that leave the process are shapes a model produced."""
    model = ARK_EVENT_MODELS.get(event_type)
    if model is None:
        raise ValueError(f"unregistered ark.* event type: {event_type!r}")
    return model.model_validate(data).model_dump(mode="json", exclude_none=True)


def ark_sse_frame(event_type: str, data: dict) -> str:
    """The SSE frame for one `ark.*` event, built by its contract model.

    A payload that no model accepts raises here instead of reaching the panel — this is
    the serialization exit every `ark.*` frame goes through, so an emitter's ad-hoc
    dictionary cannot bypass the contract."""
    payload = validate_ark_payload(event_type, data)
    return f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
