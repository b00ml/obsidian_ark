"""The `/v1/annotations` HTTP surface, end to end through a real `ark serve`.

Spec 3b seam 2 (批注 HTTP 契约). Every observation is public: the HTTP answer, the vault file the
service wrote, the note's own bytes, `git log`, and the MCP tools a review remark must never
pollute. The restart case runs on the same temp vault, so "it persisted" is a file observed after
the service stopped and started again — not an in-memory cache.
"""

import asyncio
import hashlib
import json

import httpx
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

NOTE = "# 长文\n\n第一段，用来做引言。\n\n## 小节\n\n需要删减的句子。\n\n## 另一节\n\n结尾。\n"
NOTE_PATH = "笔记/长文.md"


def tool(server, name: str, arguments: dict, timeout: float = 60):
    """One tool call over the real `/mcp` transport, with the service's own token."""

    async def run():
        async with httpx2.AsyncClient(headers=server.headers, timeout=timeout) as http:
            async with Client(streamable_http_client(server.base + "/mcp", http_client=http)) as client:
                return await client.call_tool(name, arguments)

    return asyncio.run(run())


def _seed_note(server, text: str = NOTE, path: str = NOTE_PATH) -> None:
    target = server.vault / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def _anchor(text: str, note: str, line: int, heading: str | None) -> dict:
    before, _, after = note.partition(text)
    return {
        "exact": text,
        "prefix": before[-32:],
        "suffix": after[:32],
        "heading": heading,
        "line_hint": [line, line],
        "base_hash": hashlib.sha256(note.encode("utf-8")).hexdigest(),
    }


def _create(http: httpx.Client, **body) -> dict:
    payload = {
        "path": NOTE_PATH,
        "scope": "selection",
        "tag": "delete",
        "anchor": _anchor("需要删减的句子。", NOTE, 7, "小节"),
        "comment": "这句是废话，删掉。",
    }
    payload.update(body)
    response = http.post("/v1/annotations", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _list(http: httpx.Client, **params) -> dict:
    response = http.get("/v1/annotations", params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def annotated(start_serve):
    """A served vault with the fixture note seeded and one selection annotation."""
    server = start_serve()
    _seed_note(server)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        created = _create(http)
    return server, created


def test_a_created_annotation_is_read_back_with_its_range_and_the_note_hash(annotated):
    server, created = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        listed = _list(http, path=NOTE_PATH, status="open")

    assert listed["note_path"] == NOTE_PATH
    assert listed["content_hash"] == hashlib.sha256(NOTE.encode("utf-8")).hexdigest()
    (item,) = listed["annotations"]
    assert item["id"] == created["id"]
    assert (item["tag"], item["status"], item["scope"]) == ("delete", "open", "selection")
    assert item["comment"] == "这句是废话，删掉。"
    assert item["line_range"] == [7, 7]
    assert item["drifted"] is False
    assert listed["open_counts"] == {NOTE_PATH: 1}


def test_a_page_annotation_carries_a_comment_and_no_range(annotated):
    server, _ = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        page = _create(http, scope="page", tag="idea", anchor=None, comment="整篇需要换一个叙述视角。")
        listed = _list(http, path=NOTE_PATH)

    by_id = {item["id"]: item for item in listed["annotations"]}
    assert by_id[page["id"]]["scope"] == "page"
    assert by_id[page["id"]]["anchor"] is None
    assert by_id[page["id"]]["line_range"] is None


def test_two_notes_list_their_own_annotations_and_the_counts_of_both(annotated):
    server, _ = annotated
    _seed_note(server, "# 短文\n\n另一句。\n", "笔记/短文.md")
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        _create(http, path="笔记/短文.md", scope="page", tag="verify", anchor=None, comment="核实这个数字。")
        everything = _list(http, status="all")
        only_short = _list(http, path="笔记/短文.md")

    assert {item["note_path"] for item in everything["annotations"]} == {NOTE_PATH, "笔记/短文.md"}
    assert everything["note_path"] is None and everything["content_hash"] is None
    assert everything["open_counts"] == {NOTE_PATH: 1, "笔记/短文.md": 1}
    assert [item["note_path"] for item in only_short["annotations"]] == ["笔记/短文.md"]


def test_the_status_filter_narrows_the_set_and_all_keeps_both(annotated):
    """A resolved row reaches the filter from the stored file the same way an Agent's核销 will."""
    server, created = annotated
    stored_rel = f"ark/annotations/{hashlib.sha256(NOTE_PATH.encode()).hexdigest()[:16]}.json"
    stored = json.loads((server.vault / stored_rel).read_text(encoding="utf-8"))
    stored["annotations"][0].update({"status": "resolved", "resolved_at": "2026-11-30T12:00:00+08:00"})
    (server.vault / stored_rel).write_text(json.dumps(stored, ensure_ascii=False), encoding="utf-8")

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        opened = _list(http, path=NOTE_PATH, status="open")
        resolved = _list(http, path=NOTE_PATH, status="resolved")
        everything = _list(http, path=NOTE_PATH, status="all")

    assert opened["annotations"] == []
    assert [item["id"] for item in resolved["annotations"]] == [created["id"]]
    assert [item["id"] for item in everything["annotations"]] == [created["id"]]
    assert opened["open_counts"] == {}  # nothing open left on this note


def test_an_unknown_note_path_is_an_explicit_error_not_an_empty_list(annotated):
    server, _ = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        listed = http.get("/v1/annotations", params={"path": "笔记/没有这篇.md"})
        created = http.post(
            "/v1/annotations",
            json={"path": "笔记/没有这篇.md", "scope": "page", "tag": "idea", "comment": "x"},
        )

    assert listed.status_code == 404
    assert "笔记/没有这篇.md" in listed.json()["detail"]
    assert created.status_code == 404
    assert "笔记/没有这篇.md" in created.json()["detail"]


def test_a_path_that_escapes_the_vault_is_refused(annotated):
    server, _ = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        answered = http.get("/v1/annotations", params={"path": "../outside.md"})
        ark_file = http.get("/v1/annotations", params={"path": "ark/annotations/x.json"})

    assert answered.status_code == 400
    assert ark_file.status_code == 400


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ({"scope": "chapter"}, "scope"),
        ({"tag": "typo"}, "tag"),
        ({"tag": "idea", "comment": "   "}, "comment"),
        ({"scope": "selection", "anchor": None}, "anchor"),
    ],
)
def test_an_invalid_annotation_body_is_refused_and_writes_nothing(annotated, body, why):
    server, _ = annotated
    payload = {
        "path": NOTE_PATH,
        "scope": "selection",
        "tag": "delete",
        "anchor": _anchor("需要删减的句子。", NOTE, 7, "小节"),
        "comment": "没问题",
    }
    payload.update(body)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        response = http.post("/v1/annotations", json=payload)
        listed = _list(http, path=NOTE_PATH)

    assert response.status_code == 422, response.text
    assert why in response.text
    assert len(listed["annotations"]) == 1  # the fixture's own annotation, unchanged


def test_annotations_survive_a_service_restart(annotated):
    server, created = annotated
    server.restart()

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        listed = _list(http, path=NOTE_PATH)

    assert [item["id"] for item in listed["annotations"]] == [created["id"]]
    assert listed["annotations"][0]["comment"] == "这句是废话，删掉。"


def test_annotations_never_pollute_retrieval_and_never_touch_the_note(annotated):
    server, created = annotated
    before = (server.vault / NOTE_PATH).read_bytes()
    graph = json.loads(tool(server, "links", {"path": NOTE_PATH}).content[0].text)
    marker = "批注暗号ZK9"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        _create(http, scope="page", tag="idea", anchor=None, comment=f"{marker} 这段要重写。")

    assert (server.vault / NOTE_PATH).read_bytes() == before
    search = tool(server, "search", {"query": marker})
    assert search.structured_content["result"] == []
    recall = tool(server, "recall", {"query": marker})
    assert [r for r in recall.structured_content["results"] if r["source"] == "note"] == []
    listed = tool(server, "query_notes", {"limit": 200})
    assert "ark/annotations" not in json.dumps(listed.structured_content["result"], ensure_ascii=False)
    assert json.loads(tool(server, "links", {"path": NOTE_PATH}).content[0].text) == graph
