"""The `/v1/annotations` HTTP surface, end to end through a real `ark serve`.

Spec 3b seam 2 (批注 HTTP 契约). Every observation is public: the HTTP answer, the vault file the
service wrote, the note's own bytes, `git log`, and the MCP tools a review remark must never
pollute. The restart case runs on the same temp vault, so "it persisted" is a file observed after
the service stopped and started again — not an in-memory cache.
"""

import asyncio
import hashlib
import json
import subprocess

import httpx
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

NOTE = "# 长文\n\n第一段，用来做引言。\n\n## 小节\n\n需要删减的句子。\n\n## 另一节\n\n结尾。\n"
NOTE_PATH = "笔记/长文.md"


def _git_log(vault) -> str:
    """The vault's committed history, so "this call made no commit" is an observation."""
    return subprocess.run(
        ["git", "log", "--format=%H %s"],
        cwd=vault,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def _annotation_rel(note_path: str) -> str:
    """Where a note's annotation file lives; hashing is the storage module's one rule."""
    return f"ark/annotations/{hashlib.sha256(note_path.encode('utf-8')).hexdigest()[:16]}.json"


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


# ------------------------------------------------------- elastic anchoring (ticket 03)


def test_an_edit_elsewhere_reports_the_passage_where_it_is_now_and_does_not_drift(annotated):
    """The user typed above the sentence: the range follows it, and nothing is marked drifted."""
    server, created = annotated
    _seed_note(server, "# 长文\n\n新加的一行。\n\n" + NOTE.split("\n", 2)[2])

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        listed = _list(http, path=NOTE_PATH)

    (item,) = listed["annotations"]
    assert item["id"] == created["id"]
    assert item["line_range"] == [9, 9]
    assert item["drifted"] is False


def test_a_deleted_passage_drifts_to_its_heading_rather_than_pointing_nowhere(annotated):
    """The sentence is gone: `定位` still has a place to go — its section — and says why."""
    server, created = annotated
    _seed_note(server, NOTE.replace("需要删减的句子。", "换成了完全不同的一句。"))

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        listed = _list(http, path=NOTE_PATH)

    (item,) = listed["annotations"]
    assert item["id"] == created["id"]
    assert item["line_range"] == [5, 5]  # the `## 小节` heading line
    assert item["drifted"] is True


def test_a_deleted_passage_in_a_deleted_section_drifts_to_the_top(annotated):
    """No passage and no section: the document start, still honestly marked as drifted."""
    server, _ = annotated
    _seed_note(
        server,
        NOTE.replace("需要删减的句子。", "换掉了。").replace("## 小节", "（这一节被删了）"),
    )

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        listed = _list(http, path=NOTE_PATH)

    (item,) = listed["annotations"]
    assert item["line_range"] == [1, 1]
    assert item["drifted"] is True


# ------------------------------------------------------- migration (ticket 03)


def test_renaming_a_note_carries_its_annotations_and_commits_nothing(annotated):
    """The real host flow: Obsidian renames the file, *then* tells the server.

    Afterwards the new path lists the remark and the old path lists nothing. The call is a
    workspace write by design (ADR 0005): a human renaming a note is not an Ark operation, so
    the vault's history is exactly as long as it was.
    """
    server, created = annotated
    log_before = _git_log(server.vault)
    # The host's own rename, before our hook can run — this is why the route takes two paths
    # instead of deriving one: `from_path` is already gone by the time it is called.
    (server.vault / "归档").mkdir(parents=True, exist_ok=True)
    (server.vault / NOTE_PATH).replace(server.vault / "归档/长文.md")

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        answered = http.post(
            "/v1/annotations/migrate",
            json={"from_path": NOTE_PATH, "to_path": "归档/长文.md"},
        )
        moved = _list(http, path="归档/长文.md", status="all")
        old = http.get("/v1/annotations", params={"path": NOTE_PATH})

    assert answered.status_code == 200, answered.text
    assert answered.json() == {"from_path": NOTE_PATH, "to_path": "归档/长文.md", "moved": 1}
    assert [item["id"] for item in moved["annotations"]] == [created["id"]]
    assert moved["annotations"][0]["note_path"] == "归档/长文.md"
    # The old path holds nothing: its note is gone, and its annotation file went with it.
    assert old.status_code == 404
    assert not (server.vault / _annotation_rel(NOTE_PATH)).exists()
    assert _git_log(server.vault) == log_before


def test_migrating_with_the_old_note_still_in_place_leaves_nothing_under_the_old_path(annotated):
    """The other half of "the old path returns empty": the note there simply has no remarks."""
    server, created = annotated
    _seed_note(server, NOTE, "归档/长文.md")

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        answered = http.post(
            "/v1/annotations/migrate",
            json={"from_path": NOTE_PATH, "to_path": "归档/长文.md"},
        )
        old = _list(http, path=NOTE_PATH, status="all")
        moved = _list(http, path="归档/长文.md", status="all")

    assert answered.status_code == 200, answered.text
    assert old["annotations"] == []
    assert old["open_counts"] == {}
    assert [item["id"] for item in moved["annotations"]] == [created["id"]]


def test_migrating_a_note_that_has_no_annotations_is_a_no_op_not_an_error(annotated):
    """A host may call the hook after every rename without first asking whether it needs to."""
    server, _ = annotated
    _seed_note(server, "# 短文\n\n另一句。\n", "笔记/短文.md")

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        answered = http.post(
            "/v1/annotations/migrate",
            json={"from_path": "笔记/短文.md", "to_path": "归档/短文.md"},
        )

    assert answered.status_code == 200, answered.text
    assert answered.json()["moved"] == 0


def test_migrating_onto_a_path_that_already_has_annotations_is_refused(annotated):
    """Two notes' review records never merge; the refusal names the conflict."""
    server, created = annotated
    _seed_note(server, "# 短文\n\n另一句。\n", "笔记/短文.md")
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        _create(http, path="笔记/短文.md", scope="page", tag="idea", anchor=None, comment="短文的想法。")
        answered = http.post(
            "/v1/annotations/migrate",
            json={"from_path": NOTE_PATH, "to_path": "笔记/短文.md"},
        )
        kept = _list(http, path=NOTE_PATH, status="all")

    assert answered.status_code == 409
    assert "annotations already exist" in answered.json()["detail"]
    assert [item["id"] for item in kept["annotations"]] == [created["id"]]


def test_migrating_out_of_the_vault_or_into_arks_own_area_is_refused(annotated):
    server, _ = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        outside = http.post(
            "/v1/annotations/migrate",
            json={"from_path": NOTE_PATH, "to_path": "../外面.md"},
        )
        ark_file = http.post(
            "/v1/annotations/migrate",
            json={"from_path": NOTE_PATH, "to_path": "ark/annotations/x.json"},
        )
        blank = http.post(
            "/v1/annotations/migrate", json={"from_path": NOTE_PATH, "to_path": "   "}
        )

    assert outside.status_code == 400
    assert ark_file.status_code == 400
    assert blank.status_code == 422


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
