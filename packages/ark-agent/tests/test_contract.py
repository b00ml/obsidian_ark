"""The single-source /v1 + ark.* contract: models, wire gate, and schema snapshot.

Spec 3a seam 1 (前后端单源契约门禁), backend side. Every observation is public: the
OpenAPI the app exports, the SSE frames a client actually receives, and the committed
`contract.schema.json` snapshot versus a live offline export. Nothing here reads an
agent attribute; a backend field that changes without re-exporting the snapshot fails
on byte comparison, and a frame that bypasses the contract fails model validation.
"""

import asyncio
import json
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ark_agent import contracts
from ark_agent.contracts import ARK_EVENT_MODELS
from ark_agent.sessions import SessionManager
from ark_agent.usage import UsageTracker
from ark_agent.v1 import create_router, sse_stream
from ark_core import session_store
from ark_core.config import load_config
from ark_core.server import create_server
from test_confirmation import run_turn, setup

#: The exact event set the backend may put on the wire — no more, no fewer.
TEN_EVENTS = frozenset(
    {
        "ark.session",
        "ark.tool_call",
        "ark.tool_result",
        "ark.pending_action",
        "ark.steer",
        "ark.snapshot",
        "ark.error",
        "ark.references",
        "ark.plan",
        "ark.failover",
    }
)

SNAPSHOT_PATH = Path(__file__).resolve().parents[1] / "contract.schema.json"

STEER_TEXT = "先把第三步改成核对引用"

CONTRACT_TOML = """vault = "."

[model]
chat = "openai/fake-chat"
chat_api_base = "{api_base}"
{fallbacks}
[budget.agent]
session_tokens = {session_tokens}
daily_tokens = 10000000
"""


def tool_call(name: str, call_id: str, **arguments) -> dict:
    """One scripted FakeModel reply carrying a single OpenAI-shaped tool call."""
    return {
        "tool_calls": [
            {
                "index": 0,
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
            }
        ]
    }


def make_vault(tmp_path: Path) -> Path:
    """A git vault with a note, so a turn's writes commit like they do under `ark serve`."""
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "test.md").write_text("# Test\nHello from test note", encoding="utf-8")
    git = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com"]
    subprocess.run([*git, "init", "-q"], cwd=vault, check=True, capture_output=True)
    subprocess.run([*git, "add", "-A"], cwd=vault, check=True, capture_output=True)
    subprocess.run([*git, "commit", "-q", "-m", "initial"], cwd=vault, check=True, capture_output=True)
    return vault


def build_app(vault: Path, fake_model, *, session_tokens: int = 1000000, fallbacks: str = ""):
    """A FastAPI app over the /v1 router, backed by the FakeModel endpoint."""
    (vault / "ark.toml").write_text(
        CONTRACT_TOML.format(
            api_base=fake_model.api_base,
            fallbacks=fallbacks,
            session_tokens=session_tokens,
        ),
        encoding="utf-8",
    )
    config = load_config(vault / "ark.toml")
    session_manager = SessionManager(
        config, vault, timeout_minutes=30, core_server=create_server(config, recover=False)
    )
    app = FastAPI()
    app.include_router(create_router(config, session_manager, UsageTracker(vault)))
    return app, session_manager


def client_for(vault: Path, fake_model, **kwargs) -> TestClient:
    app, _ = build_app(vault, fake_model, **kwargs)
    return TestClient(app)


@pytest.fixture
def v1_app_client(tmp_path, fake_model):
    return client_for(make_vault(tmp_path), fake_model)


def parse_sse(response) -> list[tuple[str, dict]]:
    """Every (event, data) pair the stream carried; `chunk` for bare data lines."""
    seen: list[tuple[str, dict]] = []
    event = None
    for line in response.iter_lines():
        line = line.decode("utf-8") if isinstance(line, bytes) else line
        if line.startswith("event:"):
            event = line[len("event:") :].strip()
        elif line.startswith("data:"):
            data = line[len("data:") :].strip()
            if data == "[DONE]":
                return seen
            seen.append((event or "chunk", json.loads(data)))
            event = None
    return seen


def ark_frames(seen: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    return [(event, data) for event, data in seen if event.startswith("ark.")]


def turn(v1_client: TestClient, *, session_id: str | None = None, text: str = "整理一下") -> list[tuple[str, dict]]:
    body: dict = {"model": "ark", "stream": True, "messages": [{"role": "user", "content": text}]}
    if session_id:
        body["ark"] = {"session_id": session_id}
    with v1_client.stream("POST", "/v1/chat/completions", json=body) as response:
        assert response.status_code == 200
        return parse_sse(response)


# ---------------------------------------------------------------------- the model registry


def test_all_ten_ark_events_have_one_contract_model_each():
    assert set(ARK_EVENT_MODELS) == TEN_EVENTS


def test_contract_models_reject_drifted_payloads():
    """The gate has teeth: legacy heterogeneous error shapes, unknown tool states,
    unknown plan statuses and idealized-but-never-emitted failover fields all refuse."""
    with pytest.raises(ValidationError):
        contracts.ArkErrorEvent.model_validate({"error": "boom", "category": "server"})
    with pytest.raises(ValidationError):
        contracts.ToolResultEvent.model_validate(
            {"tool": "x", "call_id": "c", "ok": True, "state": "exploded", "result": "r"}
        )
    with pytest.raises(ValidationError):
        contracts.PlanEvent.model_validate({"steps": [{"title": "x", "status": "later"}]})
    with pytest.raises(ValidationError):
        contracts.SessionEvent.model_validate({"session_id": "s"})
    # ark.failover is defined strictly against what the backend emits
    # (`failed_model` / `category` / `detail` / `next_model` / `at`); the idealized
    # {from_model, to_model, reason, attempt} shape was never on the wire.
    with pytest.raises(ValidationError):
        contracts.FailoverEvent.model_validate(
            {"from_model": "a", "to_model": "b", "reason": "r", "attempt": 1}
        )


# ---------------------------------------------------------------------- /v1 OpenAPI


def test_every_v1_route_documents_a_response_contract(v1_app_client: TestClient):
    """Every /v1 REST route binds an explicit response model — including the routes
    that used to return bare dicts — so the OpenAPI export carries them."""
    schema = v1_app_client.app.openapi()
    operations = {}
    for path, ops in schema["paths"].items():
        for method, op in ops.items():
            if method in {"get", "post", "patch", "delete", "put"}:
                operations[f"{method.upper()} {path}"] = op

    documented = {
        "GET /v1/models",
        "POST /v1/models/check",
        "POST /v1/creation/inline",
        "POST /v1/sessions/{session_id}/steer",
        "POST /v1/sessions/{session_id}/end",
        "GET /v1/sessions",
        "GET /v1/sessions/{session_id}",
        "PATCH /v1/sessions/{session_id}",
        "POST /v1/turns/{turn_id}/feedback",
        "GET /v1/turns/feedback",
        "GET /v1/annotations",
        "POST /v1/annotations",
        "POST /v1/annotations/migrate",
        "PATCH /v1/annotations/{annotation_id}",
        "DELETE /v1/annotations/{annotation_id}",
        "POST /v1/annotations/clear-resolved",
        "GET /v1/annotations/export",
    }
    for key in documented:
        assert key in operations, f"route missing from OpenAPI: {key}"
        responses = operations[key].get("responses", {})
        assert responses.get("200", {}).get("content"), f"no response schema for {key}"

    # The streaming routes exist too; their wire is the SSE event contract below.
    assert "POST /v1/chat/completions" in operations
    assert "POST /v1/actions/{action_id}" in operations

    components = schema["components"]["schemas"]
    for name in (
        "SessionListResponse",
        "SessionDetailResponse",
        "SessionRenameResponse",
        "SteerResponse",
        "SessionEndResponse",
        "TurnFeedbackResponse",
        "TurnFeedbackListResponse",
        "ModelsResponse",
        "ModelCheckResponse",
        "AnnotationCreateRequest",
        "AnnotationItem",
        "AnnotationListResponse",
        "AnnotationAnchor",
        "AnnotationMigrateRequest",
        "AnnotationMigrateResponse",
        "AnnotationFilter",
        "AnnotationUpdateRequest",
        "AnnotationDeleteRequest",
        "AnnotationDeleteResponse",
        "AnnotationClearResolvedRequest",
        "AnnotationClearResolvedResponse",
        "AnnotationExportResponse",
        "InlineRewriteRequest",
        "InlineRewriteResponse",
        "InlineRewriteUsage",
    ):
        assert name in components, f"response model missing from components: {name}"


def test_annotation_payloads_bind_their_enums_into_the_single_source_contract(tmp_path, fake_model):
    """The three annotation vocabularies exist once, in `contracts`, and the committed
    snapshot exports them — a renamed tag or status fails the byte-equality test above."""
    from ark_agent.contracts import AnnotationScope, AnnotationStatus, AnnotationTag

    assert [str(v) for v in AnnotationScope] == ["selection", "page"]
    assert [str(v) for v in AnnotationTag] == ["delete", "rewrite", "expand", "verify", "idea"]
    assert [str(v) for v in AnnotationStatus] == ["open", "resolved"]

    schema = client_for(make_vault(tmp_path), fake_model).app.openapi()["components"]["schemas"]
    components = {
        name: {str(v) for v in component.get("enum", [])}
        for name, component in schema.items()
        if component.get("enum")
    }
    assert components["AnnotationTag"] == {str(v) for v in AnnotationTag}
    assert components["AnnotationStatus"] == {str(v) for v in AnnotationStatus}
    assert components["AnnotationScope"] == {str(v) for v in AnnotationScope}


def test_the_inline_rewrite_contract_pins_its_actions_enums_and_response_fields():
    """微伴写's wire shape, read off the exported snapshot: the four actions, and a response
    that always names the serving model so a fallback is never guessed."""
    from ark_agent.contract_snapshot import build_snapshot

    schemas = build_snapshot()["openapi"]["components"]["schemas"]
    request = schemas["InlineRewriteRequest"]
    assert set(request["required"]) == {"text", "action"}
    assert set(request["properties"]) == {
        "text",
        "action",
        "instruction",
        "context_before",
        "context_after",
        "note_path",
    }
    # `action` is a $ref to the shared action enum; the enum itself names the four presets.
    assert schemas["InlineRewriteAction"]["enum"] == ["concise", "polish", "expand", "custom"]

    response = schemas["InlineRewriteResponse"]
    assert set(response["required"]) == {"model", "rewritten"}
    assert set(response["properties"]) == {"rewritten", "model", "fallback_from", "usage"}
    assert set(schemas["InlineRewriteUsage"]["properties"]) == {"prompt", "completion", "total"}


def test_snapshot_export_merges_openapi_with_all_ten_sse_events():
    from ark_agent.contract_snapshot import build_snapshot

    snapshot = build_snapshot()
    assert set(snapshot["sse_events"]) == TEN_EVENTS
    paths = snapshot["openapi"]["paths"]
    assert "/v1/sessions" in paths and "/v1/chat/completions" in paths


def test_committed_snapshot_is_byte_identical_to_the_live_export():
    """A backend field changed without re-exporting the snapshot fails right here."""
    from ark_agent.contract_snapshot import snapshot_json

    assert snapshot_json().encode("utf-8") == SNAPSHOT_PATH.read_bytes()


def test_snapshot_export_is_deterministic():
    from ark_agent.contract_snapshot import snapshot_json

    assert snapshot_json() == snapshot_json()


# ---------------------------------------------------------------------- /v1 REST round trip


def test_previously_bare_routes_return_contract_valid_bodies(tmp_path, fake_model):
    """Sessions list/detail/rename/end and turn feedback — the routes that used to
    return bare dicts — answer with payloads their response models accept."""
    vault = make_vault(tmp_path)
    record = session_store.new_record("sess-1")
    session_store.save(vault, record)
    session_store.append_turn(
        vault,
        "sess-1",
        {
            "turn_id": "t1",
            "at": "2026-11-29T10:00:00+08:00",
            "user": "第一句话",
            "assistant": "第一句回答",
            "tools": [],
            "usage": {"input": 5, "output": 7},
        },
    )
    client = client_for(vault, fake_model)

    listing = contracts.SessionListResponse.model_validate(client.get("/v1/sessions").json())
    assert [row.session_id for row in listing.data] == ["sess-1"]

    detail = contracts.SessionDetailResponse.model_validate(client.get("/v1/sessions/sess-1").json())
    assert detail.turns[0]["user"] == "第一句话"

    renamed = contracts.SessionRenameResponse.model_validate(
        client.patch("/v1/sessions/sess-1", json={"title": "用户起的名字"}).json()
    )
    assert renamed.title == "用户起的名字"

    ended = contracts.SessionEndResponse.model_validate(client.post("/v1/sessions/sess-1/end").json())
    assert ended.status == "skipped"  # not in memory: nothing to checkpoint

    feedback = contracts.TurnFeedbackResponse.model_validate(
        client.post("/v1/turns/t1/feedback", json={"rating": "down", "reason": "答非所问"}).json()
    )
    assert feedback.rating == "down"

    listed = contracts.TurnFeedbackListResponse.model_validate(client.get("/v1/turns/feedback").json())
    assert [entry.turn_id for entry in listed.data] == ["t1"]

    steer_response = client.post("/v1/sessions/sess-1/steer", json={"message": "插一句"})
    assert steer_response.status_code == 409  # no active turn in a session that is not open
    assert client.delete("/v1/sessions/sess-1").status_code == 204


def test_models_and_probe_routes_return_contract_valid_bodies(v1_app_client: TestClient, fake_model):
    models = contracts.ModelsResponse.model_validate(v1_app_client.get("/v1/models").json())
    assert models.data[0].id == "openai/fake-chat"
    assert set(models.tiers) == {"auto", "chat"}

    probe = contracts.ModelCheckResponse.model_validate(v1_app_client.post("/v1/models/check", json={}).json())
    assert probe.ok is True and probe.category == "ok"


# ---------------------------------------------------------------------- SSE frames on the wire


def test_a_plain_turn_only_emits_contract_valid_frames(v1_app_client: TestClient, fake_model):
    """Plan + read + vault write + answer: every ark.* frame the client sees validates,
    and the planned event types all arrive. The write's turn ends with a snapshot that
    carries the commit the vault write made."""
    fake_model.script = [
        tool_call("ark_plan", "call_p", steps=[
            {"title": "读取笔记", "status": "in_progress"},
            {"title": "回答用户", "status": "pending"},
        ]),
        tool_call("mcp__ark-core__read", "call_r", path="test.md"),
        tool_call("mcp__ark-core__write", "call_w", path="note.md", content="# 新内容", mode="create"),
        {"content": "笔记读完了，也写好了。"},
    ]

    seen = turn(v1_app_client, session_id="sess-plain")

    events = {event for event, _ in ark_frames(seen)}
    assert {"ark.session", "ark.tool_call", "ark.tool_result", "ark.plan", "ark.snapshot", "ark.references"} <= events

    for event, data in ark_frames(seen):
        ARK_EVENT_MODELS[event].model_validate(data)  # raises on drift

    (session_frame,) = [data for event, data in ark_frames(seen) if event == "ark.session"]
    assert session_frame["session_id"] == "sess-plain" and session_frame["turn_id"]
    (plan_frame,) = [data for event, data in ark_frames(seen) if event == "ark.plan"]
    assert [step["status"] for step in plan_frame["steps"]] == ["in_progress", "pending"]
    (references,) = [data for event, data in ark_frames(seen) if event == "ark.references"]
    assert references["references"][0]["path"] == "test.md"
    # the final snapshot names the commit the vault write made, and the turn's totals
    (final,) = [data for data in (d for e, d in ark_frames(seen) if e == "ark.snapshot") if "commit" in data]
    assert final["commit"] and isinstance(final["files"], int)
    assert set(final["totals"]) == {"input", "output"} and all(isinstance(v, int) for v in final["totals"].values())
    tools = [data["tool"] for data in (d for e, d in ark_frames(seen) if e == "ark.tool_call")]
    assert tools == ["ark_plan", "mcp__ark-core__read", "mcp__ark-core__write"]


def test_an_external_write_pauses_at_the_contract_and_approval_resumes_through_it(
    start_serve, fake_model, tmp_path
):
    """An outside write pauses as `ark.pending_action`; nothing runs until the user's
    decision, and the approval stream's frames pass the contract too. Real `ark serve`:
    the decision rides POST /v1/actions/<id>, the same route the panel calls."""
    server, call_log = setup(start_serve, fake_model, tmp_path, tools=("write_file",))
    fake_model.script = [
        tool_call("mcp__ext__write_file", call_id="call_w", path="outside.txt", content="hi"),
        {"content": "写好了。"},
    ]

    seen = run_turn(server, decision="approve")

    (pending,) = [data for event, data in ark_frames(seen) if event == "ark.pending_action"]
    contracts.PendingActionEvent.model_validate(pending)
    assert pending["tool"] == "mcp__ext__write_file" and pending["summary"]
    assert pending["turn_id"] and pending["arguments"]["path"] == "outside.txt"
    results = [data for event, data in ark_frames(seen) if event == "ark.tool_result"]
    assert results and results[0]["ok"] is True and results[0]["state"] == "ok"
    assert "Fake result" in results[0]["result"]
    assert [call["arguments"]["path"] for call in json.loads(call_log.read_text(encoding="utf-8"))] == ["outside.txt"]
    for event, data in ark_frames(seen):
        ARK_EVENT_MODELS[event].model_validate(data)


def test_failover_frame_matches_what_the_backend_actually_emits(tmp_path, fake_model):
    """A 503 before the first byte hands the step to the fallback; the ark.failover
    frame carries the real payload (`failed_model` / `category` / `detail` /
    `next_model` / `at`) and validates against the contract model."""
    vault = make_vault(tmp_path)
    client = client_for(vault, fake_model, fallbacks='fallbacks = ["openai/fake-backup"]\n')
    fake_model.route("fake-chat", [{"status": 503}])
    fake_model.route("fake-backup", [{"content": "备用答案"}])

    seen = turn(client)

    (switch,) = [data for event, data in ark_frames(seen) if event == "ark.failover"]
    contracts.FailoverEvent.model_validate(switch)
    assert switch["failed_model"] == "openai/fake-chat"
    assert switch["category"] == "upstream"
    assert switch["next_model"] == "openai/fake-backup"
    assert switch["detail"] and switch["at"]
    assert [data for event, data in ark_frames(seen) if event == "ark.error"] == []


def test_model_error_and_budget_refusal_both_emit_the_canonical_ark_error(
    tmp_path, fake_model
):
    """Turn business errors carry `{code, message, category?, turn_id?}` — never the
    legacy heterogeneous `{error, category}` shape."""
    vault = make_vault(tmp_path)
    client = client_for(vault, fake_model)
    fake_model.script = [{"status": 503}]
    (error,) = [data for event, data in ark_frames(turn(client)) if event == "ark.error"]
    contracts.ArkErrorEvent.model_validate(error)
    assert error["code"] == "model" and error["category"] == "model"
    assert error["message"] and error["turn_id"]

    broke_parent = tmp_path / "broke"
    broke_parent.mkdir()
    broke = make_vault(broke_parent)
    broke_client = client_for(broke, fake_model, session_tokens=1)
    assert turn(broke_client, session_id="sess-budget")  # the first turn is allowed, spends past the cap
    (budget,) = [data for event, data in ark_frames(turn(broke_client, session_id="sess-budget")) if event == "ark.error"]
    contracts.ArkErrorEvent.model_validate(budget)
    assert budget["code"] == "budget" and budget["turn_id"]


def test_a_top_level_stream_exception_emits_the_canonical_ark_error():
    """The SSE serialization exit's own catch-all reports `ark.error` in the unified
    shape — the legacy `{"error": ..., "category": ...}` payload is gone."""

    async def exploding():
        raise RuntimeError("boom: 流已损坏")
        yield {}  # pragma: no cover - makes this an async iterator

    async def collect():
        return [frame async for frame in sse_stream(exploding())]

    frames = asyncio.run(collect())
    (error_frame, done) = frames
    assert done == "data: [DONE]\n\n"
    assert error_frame.startswith("event: ark.error\n")
    payload = json.loads(error_frame.removeprefix("event: ark.error\ndata: "))
    contracts.ArkErrorEvent.model_validate(payload)
    assert payload["code"] == "server" and payload["category"] == "server"
    assert "boom" in payload["message"]
    assert "error" not in payload  # the legacy key is gone


def test_a_mid_turn_steer_reaches_the_wire_through_the_contract(tmp_path, fake_model):
    """A steer queued while the first model call is hung joins before the next model
    request, and its `ark.steer` frame carries message + turn_id."""
    vault = make_vault(tmp_path)
    app, _ = build_app(vault, fake_model)
    client = TestClient(app)
    steer_client = TestClient(app)
    fake_model.script = [
        tool_call("mcp__ark-core__read", "call_r", path="test.md"),
        {"content": "收到，马上按你说的改。"},
    ]
    fake_model.hang = True

    def steer_when_the_turn_is_running():
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not fake_model.requests:
            time.sleep(0.01)
        assert fake_model.requests, "the first model call never started"
        posted = steer_client.post(
            "/v1/sessions/sess-steer/steer", json={"message": STEER_TEXT}
        )
        assert posted.status_code == 200, posted.text
        fake_model.release.set()

    steerer = threading.Thread(target=steer_when_the_turn_is_running)
    steerer.start()
    try:
        seen = turn(client, session_id="sess-steer")
    finally:
        steerer.join()
        fake_model.release.set()

    (steered,) = [data for event, data in ark_frames(seen) if event == "ark.steer"]
    contracts.SteerEvent.model_validate(steered)
    assert steered["message"] == STEER_TEXT and steered["turn_id"]
    # the steer joins the conversation before the next model request answers it
    assert [data for event, data in ark_frames(seen) if event == "ark.tool_call"]
    assert ark_frames(seen).index(("ark.steer", steered)) < len(seen) - 1
    for event, data in ark_frames(seen):
        ARK_EVENT_MODELS[event].model_validate(data)
