"""Spec 2 ticket 04 via the real service: `turn_id` on the SSE stream, the rating sidecar.

Every scenario runs a real `ark serve` with the OpenAI-compatible FakeModel and asserts on
the stream, the vault and the sidecar only — never on agent internals. The two boundaries
the ticket is about are read at their physical locations: `.ark/turn-feedback.jsonl` off the
vault the service writes (with the vault Git worktree and Core's `ark/feedback.jsonl`
asserted untouched), and the trace annotation against `.ark/traces/` itself.
"""

import json
import subprocess
import uuid

import httpx

CHAT_MODEL = (
    '\n[model]\nchat = "openai/fake"\nchat_api_base = "{api_base}"\n'
    '\n[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 1000000\n'
)


def sse_events(text: str) -> list[tuple[str, dict]]:
    """The named ark events of one SSE response body, in order."""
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


def chat_turn(http: httpx.Client, text: str, session_id: str | None = None):
    """One chat turn over the real stream; returns (response, named events)."""
    body: dict = {
        "model": "openai/fake",
        "messages": [{"role": "user", "content": text}],
        "stream": True,
    }
    if session_id:
        body["ark"] = {"session_id": session_id}
    response = http.post("/v1/chat/completions", json=body)
    return response, sse_events(response.text)


def git_status(vault) -> str:
    return subprocess.run(
        ["git", "-c", "core.quotepath=off", "status", "--porcelain"],
        cwd=vault, capture_output=True, text=True, encoding="utf-8",
    ).stdout


def git_commit_count(vault) -> int:
    out = subprocess.run(
        ["git", "rev-list", "--count", "HEAD"],
        cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout
    return int(out.strip())


def test_sse_announces_turn_id_and_carries_it_to_the_terminal_snapshot(start_serve, fake_model):
    """`ark.session` names the turn before any text exists; the terminal snapshot repeats it."""
    server = start_serve(toml=CHAT_MODEL.format(api_base=fake_model.api_base))
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        response, events = chat_turn(http, "第一轮问答")

    assert response.status_code == 200
    sessions = [data for name, data in events if name == "ark.session"]
    assert len(sessions) == 1
    session = sessions[0]
    assert session["session_id"]
    assert session["turn_id"] == str(uuid.UUID(session["turn_id"]))  # a real uuid4

    snapshots = [data for name, data in events if name == "ark.snapshot"]
    assert snapshots, "the turn must end in at least one snapshot"
    assert all(snapshot["turn_id"] == session["turn_id"] for snapshot in snapshots)
    final = snapshots[-1]
    assert "totals" in final  # the turn's own closing snapshot, not a mid-step one

    # The announced id is the id the turn's trace was written under.
    trace = server.vault / ".ark" / "traces"
    matches = [p for p in trace.rglob("*.json") if p.stem == session["turn_id"]]
    assert len(matches) == 1

    # A second turn announces its own id, not the previous one.
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        _, events_second = chat_turn(http, "第二轮问答", session_id=session["session_id"])
    second = [data for name, data in events_second if name == "ark.session"][0]
    assert second["session_id"] == session["session_id"]
    assert second["turn_id"] != session["turn_id"]


def test_rating_lands_in_the_sidecar_and_lists_back_newest_first(start_serve, fake_model):
    """POST files one JSONL record (with the trace annotation); GET lists it filtered."""
    server = start_serve(toml=CHAT_MODEL.format(api_base=fake_model.api_base))
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        _, events = chat_turn(http, "回答得不对")
        turn_id = [data for name, data in events if name == "ark.session"][0]["turn_id"]
        session_id = [data for name, data in events if name == "ark.session"][0]["session_id"]

        post = http.post(
            f"/v1/turns/{turn_id}/feedback",
            json={"rating": "down", "category": "事实错误", "reason": "漏了出处", "session_id": session_id},
        )
        assert post.status_code == 200
        record = post.json()

    # The record as written, off the sidecar file itself.
    sidecar = server.vault / ".ark" / "turn-feedback.jsonl"
    lines = sidecar.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    stored = json.loads(lines[0])
    assert stored["turn_id"] == turn_id
    assert stored["rating"] == "down"
    assert stored["category"] == "事实错误"
    assert stored["reason"] == "漏了出处"
    assert stored["session_id"] == session_id
    assert stored["recorded_at"]
    trace_path = stored["trace_path"]
    assert trace_path is not None
    assert trace_path.startswith(".ark/traces/")
    assert (server.vault / trace_path).is_file()
    assert record == stored

    # The list endpoint: newest first, rating filter, limit.
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        listed = http.get("/v1/turns/feedback").json()["data"]
        assert [row["turn_id"] for row in listed] == [turn_id]

        http.post("/v1/turns/unknown-turn/feedback", json={"rating": "up"})
        only_down = http.get("/v1/turns/feedback", params={"rating": "down"}).json()["data"]
        only_up = http.get("/v1/turns/feedback", params={"rating": "up"}).json()["data"]
        capped = http.get("/v1/turns/feedback", params={"limit": 1}).json()["data"]

    assert [row["rating"] for row in only_down] == ["down"]
    assert len(only_up) == 1 and only_up[0]["rating"] == "up"
    # The up-rating names a turn with no trace: the annotation says so.
    assert only_up[0]["trace_path"] is None
    assert len(capped) == 1 and capped[0]["turn_id"] == "unknown-turn"  # newest first


def test_rating_touches_neither_the_git_worktree_nor_the_memory_feedback_log(start_serve, fake_model):
    """The sidecar boundary: `.ark/` only, and only `.ark/turn-feedback.jsonl` inside it."""
    server = start_serve(toml=CHAT_MODEL.format(api_base=fake_model.api_base))
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        _, events = chat_turn(http, "纯问答，不写笔记")
        session = [data for name, data in events if name == "ark.session"][0]
        turn_id = session["turn_id"]

    status_before = git_status(server.vault)
    commits_before = git_commit_count(server.vault)

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        for _ in range(3):
            assert http.post(f"/v1/turns/{turn_id}/feedback", json={"rating": "down"}).status_code == 200

    assert git_status(server.vault) == status_before
    assert git_commit_count(server.vault) == commits_before
    # Core's long-term-memory feedback log is never created by a rating.
    assert not (server.vault / "ark" / "feedback.jsonl").exists()
    sidecar = server.vault / ".ark" / "turn-feedback.jsonl"
    assert len(sidecar.read_text(encoding="utf-8").splitlines()) == 3


def test_rating_rejects_an_unknown_rating_value(start_serve, fake_model):
    """`rating` is an enum: anything else is refused, nothing is written."""
    server = start_serve(toml=CHAT_MODEL.format(api_base=fake_model.api_base))
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        response = http.post("/v1/turns/some-turn/feedback", json={"rating": "meh"})

    assert response.status_code == 422
    assert not (server.vault / ".ark" / "turn-feedback.jsonl").exists()
