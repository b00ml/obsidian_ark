"""Collect's shared tool contract through real serve/MCP and plugin HTTP."""

import asyncio
import json

import httpx
import httpx2
import pytest
from ark_testkit import FakeUpstream, Response
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from test_collect_process_serve import (
    ARTICLE_HTML,
    CANONICAL,
    ENTRIES,
    MODEL_REPLY,
    SHORT_LINK,
    SUMMARY,
    commit_count,
    notes,
    start_collect,
)
from test_operation_isolation_serve import mcp
from test_collect_bili_serve import TRANSCRIBER, fake_bilibili, start_collect as start_bili_collect


@pytest.fixture
def article_upstream():
    with FakeUpstream() as fake:
        fake.route("/blog/python-tips", Response.html(ARTICLE_HTML))
        fake.route("/private", Response(403, b"forbidden"))
        yield fake


SUBMIT = "collect_submit"
STATUS = "collect_status"
STATUS_FIELDS = ("id", "title", "status", "note_path", "error", "summary")


def status_answer(entry):
    return {"entry": {key: entry[key] for key in STATUS_FIELDS}}


def tool_result(server, tool, **arguments):
    result = mcp(server, tool, arguments, timeout=60)
    assert not result.is_error, result.content
    return json.loads(result.content[0].text)


def tool_catalog(server):
    async def list_tools():
        async with httpx2.AsyncClient(headers=server.headers) as http:
            async with Client(streamable_http_client(server.base + "/mcp", http_client=http)) as client:
                return (await client.list_tools()).tools

    return asyncio.run(list_tools())


def test_article_submission_shares_http_identity_and_summary(start_serve, fake_model, article_upstream):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, article_upstream)
    catalog = {tool.name: tool for tool in tool_catalog(server)}
    assert {SUBMIT, STATUS} <= catalog.keys()
    assert set(catalog[SUBMIT].input_schema["required"]) == {"url"}
    assert set(catalog[SUBMIT].input_schema["properties"]) == {"url", "title", "template"}
    assert set(catalog[STATUS].input_schema["required"]) == {"id"}
    answer = tool_result(server, SUBMIT, url=SHORT_LINK)
    entry = answer["entry"]
    assert answer["created"] is True
    assert (entry["url"], entry["title"], entry["status"], entry["error"]) == (
        CANONICAL, "Python tips", "success", None)
    assert entry["summary"] == SUMMARY
    assert SUMMARY in (server.vault / entry["note_path"]).read_text(encoding="utf-8")
    assert tool_result(server, SUBMIT, url=CANONICAL) == {"entry": entry, "created": False}
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        assert http.post(ENTRIES, json={"url": CANONICAL}).json() == {"entry": entry, "created": False}
        assert http.get(ENTRIES).json() == {"entries": [entry], "problems": []}
    assert len(fake_model.requests) == len(notes(server)) == 1


def test_status_reports_persisted_failure_and_refuses_unknown_id(start_serve, fake_model, article_upstream):
    server = start_collect(start_serve, fake_model, article_upstream)
    answer = tool_result(server, SUBMIT, url="https://blog.example.com/private")
    entry = answer["entry"]
    assert answer["created"] is True and entry["status"] == "failed"
    assert "HTTP 403" in entry["error"]
    assert entry["summary"] is None and entry["note_path"] is None
    before = commit_count(server)
    assert tool_result(server, STATUS, id=entry["id"]) == status_answer(entry)
    unknown = mcp(server, STATUS, {"id": "c-unknown"})
    assert unknown.is_error and "no collect entry with id c-unknown" in unknown.content[0].text
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        assert http.get(ENTRIES).json() == {"entries": [entry], "problems": []}
    assert commit_count(server) == before
    assert not notes(server) and not fake_model.requests


def test_video_part_identity_is_shared_across_mcp_and_http(start_serve, fake_model, article_upstream):
    fake_model.content = MODEL_REPLY
    fake_bilibili.install(article_upstream)
    server = start_bili_collect(start_serve, fake_model, article_upstream)
    bvid = fake_bilibili.BV_MULTI
    first = tool_result(server, SUBMIT, url=f"https://www.bilibili.com/video/{bvid}")
    repeated = tool_result(server, SUBMIT, url=f"https://www.bilibili.com/video/{bvid}?p=1&utm_source=phone#top")
    second = tool_result(server, SUBMIT, url=f"https://www.bilibili.com/video/{bvid}?p=2")
    assert first["created"] and first["entry"]["status"] == "success"
    assert repeated == {"entry": first["entry"], "created": False}
    assert second["created"] and second["entry"]["id"] != first["entry"]["id"]
    assert tool_result(server, STATUS, id=second["entry"]["id"]) == status_answer(second["entry"])
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        listed = http.get(ENTRIES).json()["entries"]
        assert len(listed) == 2
        assert {entry["id"] for entry in listed} == {first["entry"]["id"], second["entry"]["id"]}
    assert len(notes(server)) == len(fake_model.requests) == 2


@pytest.mark.usefixtures("collect_scheduler_tick")
def test_video_without_subtitles_returns_and_preserves_pending_status(start_serve, fake_model, article_upstream):
    fake_bilibili.install(article_upstream)
    server = start_bili_collect(start_serve, fake_model, article_upstream, transcriber=TRANSCRIBER)
    answer = tool_result(server, SUBMIT, url=f"https://www.bilibili.com/video/{fake_bilibili.BV_NONE}")
    entry = answer["entry"]
    assert answer["created"] and entry["status"] == "pending" and entry["transcribe_job"]
    assert entry["error"] and entry["summary"] is None and entry["note_path"] is None
    assert tool_result(server, STATUS, id=entry["id"]) == status_answer(entry)
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        assert http.get(ENTRIES).json()["entries"] == [entry]
    assert not notes(server) and not fake_model.requests
