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


def test_clicking_delete_with_no_comment_is_accepted_and_reads_back_the_instruction(annotated):
    """The zero-typing `删减` path, observed from the wire: no `comment` key at all, and the
    stored remark the next listing returns carries the canonical instruction."""
    server, _ = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        posted = http.post(
            "/v1/annotations",
            json={
                "path": NOTE_PATH,
                "scope": "selection",
                "tag": "delete",
                "anchor": _anchor("需要删减的句子。", NOTE, 7, "小节"),
            },
        )
        listed = _list(http, path=NOTE_PATH)

    assert posted.status_code == 200, posted.text
    assert posted.json()["comment"] == "删除选中片段并理顺上下文衔接"
    by_id = {item["id"]: item for item in listed["annotations"]}
    assert by_id[posted.json()["id"]]["comment"] == "删除选中片段并理顺上下文衔接"


def test_a_blank_comment_on_any_other_tag_is_refused_before_anything_is_written(annotated):
    server, _ = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        refused = http.post(
            "/v1/annotations",
            json={"path": NOTE_PATH, "scope": "page", "tag": "verify", "comment": "   "},
        )
        listed = _list(http, path=NOTE_PATH)

    assert refused.status_code == 422, refused.text
    assert "comment" in refused.text
    assert len(listed["annotations"]) == 1  # the fixture's own annotation, unchanged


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


# ------------------------------------------------------------------ editing and settling


def _patch(http: httpx.Client, annotation_id: str, **body) -> httpx.Response:
    return http.patch(f"/v1/annotations/{annotation_id}", json={"path": NOTE_PATH, **body})


def test_editing_a_comment_and_its_tag_is_read_back_from_the_next_listing(annotated):
    server, created = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        edited = _patch(http, created["id"], comment="换个说法：这句要更短。", tag="rewrite")
        listed = _list(http, path=NOTE_PATH)

    assert edited.status_code == 200, edited.text
    assert (edited.json()["comment"], edited.json()["tag"]) == ("换个说法：这句要更短。", "rewrite")
    item = listed["annotations"][0]
    assert (item["comment"], item["tag"]) == ("换个说法：这句要更短。", "rewrite")
    # An edit is a hand edit: the note itself never changes.
    assert (server.vault / NOTE_PATH).read_text(encoding="utf-8") == NOTE


def test_an_edit_answers_with_the_same_live_anchor_the_list_reports(annotated):
    """`PATCH` renders through the same anchor rule as `GET`: drift is never edit-dependent.

    A single row's answer and a listing of the same row must not disagree about where it is —
    the panel keeps whichever it received last, so two rules would make the highlight flicker.
    """
    server, created = annotated
    _seed_note(server, NOTE.replace("需要删减的句子。", "换掉了。"))
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        edited = _patch(http, created["id"], comment="原文被删了，改成补一句。", tag="expand")
        listed = _list(http, path=NOTE_PATH)

    assert edited.status_code == 200, edited.text
    row = edited.json()
    assert (row["line_range"], row["drifted"]) == ([5, 5], True)
    assert (listed["annotations"][0]["line_range"], listed["annotations"][0]["drifted"]) == (
        [5, 5],
        True,
    )


def test_settling_a_remark_stamps_the_time_and_reopening_clears_it(annotated):
    server, created = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        resolved = _patch(http, created["id"], status="resolved")
        still_open = _list(http, path=NOTE_PATH, status="open")
        settled = _list(http, path=NOTE_PATH, status="resolved")

        reopened = _patch(http, created["id"], status="open")
        after = _list(http, path=NOTE_PATH, status="open")

    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolved_at"]  # a settle time, so `已解决` can be sorted by when
    assert still_open["annotations"] == [] and still_open["open_counts"] == {}
    assert [item["id"] for item in settled["annotations"]] == [created["id"]]

    assert reopened.json()["status"] == "open"
    assert reopened.json()["resolved_at"] is None  # waiting again means no settle time
    assert [item["id"] for item in after["annotations"]] == [created["id"]]
    assert after["open_counts"] == {NOTE_PATH: 1}


def test_a_patch_that_changes_nothing_leaves_the_stored_timestamps_alone(annotated):
    """An untouched field is not a write: the panel sends only what the user changed."""
    server, created = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        answered = _patch(http, created["id"], comment=created["comment"])

    assert answered.status_code == 200, answered.text
    assert answered.json()["updated_at"] == created["updated_at"]


def test_editing_an_unknown_annotation_is_a_404_and_a_blank_comment_changes_nothing(annotated):
    """`PATCH` follows the shared optional-text rule: whitespace-only means "not sent".

    An emptied comment box therefore cannot blank a stored remark — the answer comes back with
    the old words, which is what the panel then renders, so the user sees the edit did not take.
    """
    server, created = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        missing = _patch(http, "a-19990101-nope00", comment="x")
        blank = _patch(http, created["id"], comment="   ")
        bogus_status = _patch(http, created["id"], status="archived")

    assert missing.status_code == 404
    assert "a-19990101-nope00" in missing.json()["detail"]
    assert blank.status_code == 200
    assert blank.json()["comment"] == created["comment"]
    assert bogus_status.status_code == 422
    assert "status" in bogus_status.text


def test_deleting_the_last_annotation_removes_the_notes_file(annotated):
    server, created = annotated
    stored = server.vault / f"ark/annotations/{hashlib.sha256(NOTE_PATH.encode()).hexdigest()[:16]}.json"
    assert stored.exists()

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        deleted = http.request(
            "DELETE", f"/v1/annotations/{created['id']}", json={"path": NOTE_PATH}
        )
        listed = _list(http, path=NOTE_PATH, status="all")

    assert deleted.status_code == 200, deleted.text
    answer = deleted.json()
    assert answer["annotation_id"] == created["id"]
    assert answer["file_removed"] is True
    assert answer["open_remaining"] == 0
    # No empty shell is left under the managed area, and the list is a real empty state.
    assert not stored.exists()
    assert listed["annotations"] == [] and listed["open_counts"] == {}


def test_deleting_one_of_two_keeps_the_other_and_the_file(annotated):
    server, created = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        second = _create(http, scope="page", tag="idea", anchor=None, comment="整页再想想。")
        deleted = http.request("DELETE", f"/v1/annotations/{created['id']}", json={"path": NOTE_PATH})
        listed = _list(http, path=NOTE_PATH)

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["file_removed"] is False
    assert deleted.json()["open_remaining"] == 1
    assert [item["id"] for item in listed["annotations"]] == [second["id"]]


def test_deleting_an_unknown_annotation_is_a_404_and_removes_nothing(annotated):
    server, created = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        deleted = http.request("DELETE", "/v1/annotations/a-19990101-nope00", json={"path": NOTE_PATH})
        listed = _list(http, path=NOTE_PATH)

    assert deleted.status_code == 404
    assert [item["id"] for item in listed["annotations"]] == [created["id"]]


def test_clearing_resolved_reports_the_count_and_leaves_open_remarks(annotated):
    server, created = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        keep = _create(http, scope="page", tag="idea", anchor=None, comment="这条还没处理。")
        settle = _create(http, scope="page", tag="idea", anchor=None, comment="这条已经改完。")
        _patch(http, settle["id"], status="resolved")

        cleared = http.post("/v1/annotations/clear-resolved", json={"path": NOTE_PATH})
        listed = _list(http, path=NOTE_PATH, status="all")

    assert cleared.status_code == 200, cleared.text
    assert cleared.json() == {"note_path": NOTE_PATH, "removed": 1}
    remaining = {item["id"] for item in listed["annotations"]}
    assert remaining == {created["id"], keep["id"]}
    assert all(item["status"] == "open" for item in listed["annotations"])


def test_clearing_when_nothing_is_resolved_answers_zero_rather_than_failing(annotated):
    server, created = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        cleared = http.post("/v1/annotations/clear-resolved", json={"path": NOTE_PATH})
        listed = _list(http, path=NOTE_PATH)

    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["removed"] == 0
    assert [item["id"] for item in listed["annotations"]] == [created["id"]]


# ------------------------------------------------------------------ export


def test_the_export_is_one_markdown_sheet_of_the_open_remarks_in_note_order(annotated):
    server, created = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        # A second remark further down the note sorts after the first, whatever was created first.
        later = _create(
            http,
            anchor=_anchor("结尾。", NOTE, 11, "另一节"),
            comment="结尾再补一句。",
        )
        _create(http, scope="page", tag="idea", anchor=None, comment="整篇换视角。")
        exported = http.get("/v1/annotations/export", params={"path": NOTE_PATH})

    assert exported.status_code == 200, exported.text
    answer = exported.json()
    assert (answer["note_path"], answer["status"], answer["count"]) == (NOTE_PATH, "open", 3)
    text = answer["markdown"]
    assert f"`{NOTE_PATH}`" in text and "共 3 条未解决" in text
    # Each entry names its intent, its section, the quoted passage and the remark itself.
    assert "**[删减]**（位于：`小节` · 约第 7 行）" in text
    assert "> 原文：「需要删减的句子。」" in text
    assert "   - 批注：这句是废话，删掉。" in text
    # Stable order: the page remark first, then the passages from top to bottom.
    order = [text.index(marker) for marker in ("整篇换视角。", "这句是废话", "结尾再补一句。")]
    assert order == sorted(order)
    # Ids are internal bookkeeping: the sheet is instructions, not a record dump.
    assert created["id"] not in text and later["id"] not in text


def test_the_export_narrows_to_resolved_and_to_everything(annotated):
    server, created = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        _patch(http, created["id"], status="resolved")
        opened = http.get("/v1/annotations/export", params={"path": NOTE_PATH}).json()
        resolved = http.get(
            "/v1/annotations/export", params={"path": NOTE_PATH, "status": "resolved"}
        ).json()
        everything = http.get(
            "/v1/annotations/export", params={"path": NOTE_PATH, "status": "all"}
        ).json()

    assert opened["count"] == 0
    assert "没有需要处理的批注" in opened["markdown"]
    assert resolved["count"] == 1 and "这句是废话，删掉。" in resolved["markdown"]
    assert everything["count"] == 1


def test_an_unchanged_note_exports_byte_identical_text(annotated):
    """The `复制` button must not produce drift between two clicks on an unchanged note."""
    server, _ = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        first = http.get("/v1/annotations/export", params={"path": NOTE_PATH}).json()
        second = http.get("/v1/annotations/export", params={"path": NOTE_PATH}).json()

    assert first["markdown"] == second["markdown"]


def test_the_export_needs_a_path_and_refuses_an_unknown_note(annotated):
    server, _ = annotated
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        no_path = http.get("/v1/annotations/export")
        unknown = http.get("/v1/annotations/export", params={"path": "笔记/没有这篇.md"})

    assert no_path.status_code == 422  # required query parameter
    assert unknown.status_code == 404
    assert "笔记/没有这篇.md" in unknown.json()["detail"]


# ------------------------------------------------------------------ no Git noise


def test_a_full_review_session_leaves_the_vault_head_exactly_where_it_was(annotated):
    """ADR 0005's whole point: a human's annotations never manufacture Git commits."""
    server, created = annotated
    before = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@e", "rev-parse", "HEAD"],
        cwd=server.vault,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()
    status_before = subprocess.run(
        ["git", "status", "--porcelain", "--", NOTE_PATH],
        cwd=server.vault,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        second = _create(http, scope="page", tag="idea", anchor=None, comment="整页换个视角。")
        _patch(http, created["id"], comment="改一改措辞。", tag="rewrite")
        _patch(http, second["id"], status="resolved")
        _patch(http, second["id"], status="open")
        http.request("DELETE", f"/v1/annotations/{second['id']}", json={"path": NOTE_PATH})
        http.get("/v1/annotations/export", params={"path": NOTE_PATH})
        http.post("/v1/annotations/clear-resolved", json={"path": NOTE_PATH})

    after = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@e", "rev-parse", "HEAD"],
        cwd=server.vault,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()
    status_after = subprocess.run(
        ["git", "status", "--porcelain", "--", NOTE_PATH],
        cwd=server.vault,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout

    assert after == before
    assert status_after == status_before


def test_a_rename_that_missed_its_hook_is_not_listed_as_a_healthy_remark(annotated):
    """An orphaned envelope is skipped, not shown under a path it no longer belongs to.

    The shape a missed `vault.on('rename')` leaves behind: the note moved, the annotation file
    kept its old name (the hash of the old path), but its inner `note_path` was rewritten — or
    only the file moved without the envelope following. Listing it would render the remark with
    `line_range: null, drifted: false`, which a reader takes as "fine, nothing to do" while the
    range actually points nowhere. The scan therefore only trusts a file whose name hashes to the
    note it claims.
    """
    server, created = annotated
    envelope_path = server.vault / _annotation_rel(NOTE_PATH)
    stored = json.loads(envelope_path.read_text(encoding="utf-8"))
    # Claim a different note than the filename hashes to — the missed-hook shape.
    stored["note_path"] = "归档/别处.md"
    envelope_path.write_text(json.dumps(stored, ensure_ascii=False), encoding="utf-8")

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=20) as http:
        vault_wide = _list(http, status="all")

    assert vault_wide["annotations"] == []
    assert vault_wide["open_counts"] == {}

