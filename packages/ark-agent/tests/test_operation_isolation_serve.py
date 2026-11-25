"""Operation ownership through the real service's chat and MCP transports."""

import asyncio
import json
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from test_confirmation import (
    CORE_TOML,
    ENV,
    agent_commits,
    chat,
    events,
    pendings,
    resume,
    setup,
    tool_call,
    tool_calls,
)


def turn(server, session):
    client, response = chat(server, text=session, session_id=session)
    with client, response as stream:
        assert stream.status_code == 200
        return list(events(stream))


def mcp(server, tool, arguments, meta=None, timeout=None):
    async def run():
        async with httpx2.AsyncClient(headers=server.headers, timeout=timeout) as http:
            async with Client(streamable_http_client(server.base + "/mcp", http_client=http)) as client:
                return await client.call_tool(tool, arguments, meta=meta)

    return asyncio.run(run())


def agent_path_groups(server):
    return sorted(sorted(subprocess.check_output(
        ["git", "show", "--format=", "--name-only", row.split("\t")[0]], cwd=server.vault, text=True, encoding="utf-8",
    ).split()) for row in agent_commits(server))


def test_paused_chats_cannot_take_each_others_files(start_serve, fake_model, tmp_path, save_manifest):
    fake_model.script = [
        tool_calls(
            ("mcp__ark-core__write", "a1", {"path": "owned.md", "content": "A", "mode": "create"}),
            ("mcp__ext__write_file", "a2", {"path": "outside", "content": "pause"}),
        ),
        tool_calls(
            ("mcp__ark-core__write", "b1", {"path": "owned.md", "content": "B", "mode": "overwrite"}),
            ("mcp__ark-core__write", "b2", {"path": "other.md", "content": "B", "mode": "create"}),
        ),
        {"content": "B complete"},
        {"content": "A complete"},
    ]
    server, _ = setup(start_serve, fake_model, tmp_path)
    first = turn(server, "chat-a")
    assert len(pendings(first)) == 1
    operation = json.loads(next((server.vault / ".ark" / "operations").glob("*.json")).read_text())["operation_id"]
    forged = mcp(
        server, "write", {"path": "owned.md", "content": "forged", "mode": "overwrite"},
        meta={"ark/operation": operation},
    )
    assert forged.is_error and "active operation" in forged.content[0].text
    external = mcp(
        server, "write", {"path": "external.md", "content": "HTTP", "mode": "create", "host": "external-host"},
        meta={"ark/operation": operation},
    )
    assert not external.is_error
    external_history = mcp(server, "history", {"source": "external-host"}).content[0].text
    assert "write external.md" in external_history
    second = turn(server, "chat-b")
    results = [data for event, data in second if event == "ark.tool_result"]
    assert "active operation" in results[0]["result"]
    assert mcp(server, "read", {"path": "owned.md"}).content[0].text.endswith("A")
    assert len(agent_commits(server)) == 1
    resume(server, pendings(first)[0]["action_id"], "reject")
    assert len(agent_commits(server)) == 2
    assert save_manifest({
        "pending_actions": len(pendings(first)),
        "forged_write": {"error": forged.is_error, "conflict": "active operation" in forged.content[0].text},
        "external_write": {"error": external.is_error, "own_history": "write external.md" in external_history},
        "competing_results": [{"tool": r["tool"], "conflict": "active operation" in r["result"]} for r in results],
        "owned_content": (server.vault / "owned.md").read_text(),
        "agent_commit_paths": agent_path_groups(server),
    }) == {
        "pending_actions": 1, "forged_write": {"error": True, "conflict": True},
        "external_write": {"error": False, "own_history": True},
        "competing_results": [{"tool": "mcp__ark-core__write", "conflict": True},
                              {"tool": "mcp__ark-core__write", "conflict": False}],
        "owned_content": "A", "agent_commit_paths": [["other.md"], ["owned.md"]],
    }


def test_chat_and_http_share_started_collection_extension(start_serve, fake_model, save_manifest):
    fake_model.script = [
        tool_call("mcp__ark-core__article_fetch", url="not-a-url"),
        {"content": "invalid URL handled"},
    ]
    server = start_serve(
        toml='extensions = ["ark-article"]\n' + CORE_TOML.format(api_base=fake_model.api_base),
        env=ENV,
    )
    seen = turn(server, "extension-chat")
    names = {item["function"]["name"] for item in fake_model.requests[0]["tools"]}
    assert "mcp__ark-core__article_fetch" in names
    result = next(data for event, data in seen if event == "ark.tool_result")
    assert "UnsupportedProtocol" in result["result"]
    external = mcp(server, "article_fetch", {"url": "not-a-url"})
    assert external.is_error
    assert "UnsupportedProtocol" in external.content[0].text
    assert save_manifest({
        "agent_publishes_article_fetch": "mcp__ark-core__article_fetch" in names,
        "agent_tool": result["tool"], "agent_protocol_error": "UnsupportedProtocol" in result["result"],
        "mcp_error": external.is_error, "mcp_protocol_error": "UnsupportedProtocol" in external.content[0].text,
    }) == {"agent_publishes_article_fetch": True, "agent_tool": "mcp__ark-core__article_fetch",
           "agent_protocol_error": True, "mcp_error": True, "mcp_protocol_error": True}


def test_parallel_chats_commit_only_their_own_paths(start_serve, fake_model, save_manifest):
    ready = threading.Barrier(2)

    def response(body):
        if any(message.get("role") == "tool" for message in body["messages"]):
            return {"content": "complete"}
        name = next(message["content"] for message in body["messages"] if message["role"] == "user")
        ready.wait(timeout=20)
        return tool_calls(*[
            ("mcp__ark-core__write", f"{name}-{i}", {"path": f"{name}-{i}.md", "content": name, "mode": "create"})
            for i in range(3)
        ])

    fake_model.script = [response] * 4
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)
    with ThreadPoolExecutor(max_workers=2) as workers:
        turns = list(workers.map(lambda name: turn(server, name), ["parallel-a", "parallel-b"]))
    assert all(len([event for event, _ in seen if event == "ark.tool_result"]) == 3 for seen in turns)
    commits = agent_commits(server)
    assert len(commits) == 2
    assert save_manifest({
        "turn_tool_results": [[data["tool"] for event, data in seen if event == "ark.tool_result"] for seen in turns],
        "agent_commit_paths": agent_path_groups(server),
    }) == {
        "turn_tool_results": [["mcp__ark-core__write"] * 3] * 2,
        "agent_commit_paths": [[f"parallel-{name}-{i}.md" for i in range(3)] for name in ("a", "b")],
    }


def test_repeated_writes_of_one_path_make_one_turn_snapshot(start_serve, fake_model, save_manifest):
    fake_model.script = [
        tool_calls(
            ("mcp__ark-core__write", "first", {"path": "repeat.md", "content": "first", "mode": "create"}),
            ("mcp__ark-core__write", "second", {"path": "repeat.md", "content": "final", "mode": "overwrite"}),
            ("mcp__ark-core__write", "third", {"path": "repeat.md", "content": "intermediate", "mode": "overwrite"}),
            ("mcp__ark-core__write", "fourth", {"path": "repeat.md", "content": "final", "mode": "overwrite"}),
        ),
        {"content": "complete"},
    ]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)
    seen = turn(server, "repeat")
    snapshots = [data for event, data in seen if event == "ark.snapshot" and "commit" in data]
    assert len(snapshots) == 1 and snapshots[0]["files"] == 1
    subjects = subprocess.run(
        ["git", "log", "--format=%s"], cwd=server.vault, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout
    assert "snapshot repeat.md" not in subjects
    assert len(agent_commits(server)) == 1
    assert (server.vault / "repeat.md").read_text() == "final"
    assert save_manifest({
        "snapshot_files": [s["files"] for s in snapshots], "agent_commit_paths": agent_path_groups(server),
        "separate_path_snapshot": "snapshot repeat.md" in subjects,
        "final_content": (server.vault / "repeat.md").read_text(),
    }) == {"snapshot_files": [1], "agent_commit_paths": [["repeat.md"]],
           "separate_path_snapshot": False, "final_content": "final"}


def test_restart_recovers_paused_writes_and_preserves_user_edits(start_serve, fake_model, tmp_path, save_manifest):
    fake_model.script = [
        tool_calls(
            ("mcp__ark-core__write", "owned", {"path": "edited.md", "content": "agent", "mode": "create"}),
            ("mcp__ark-core__write", "safe", {"path": "recover.md", "content": "safe", "mode": "create"}),
            ("mcp__ext__write_file", "pause", {"path": "outside", "content": "pause"}),
        ),
    ]
    server, _ = setup(start_serve, fake_model, tmp_path)
    assert len(pendings(turn(server, "restart"))) == 1
    (server.vault / "edited.md").write_text("user edit", encoding="utf-8")
    server.restart()
    assert (server.vault / "edited.md").read_text() == "user edit"
    assert (server.vault / "recover.md").read_text() == "safe"
    commits = agent_commits(server)
    assert len(commits) == 1 and "Incomplete turn" in commits[0]
    paths = subprocess.run(
        ["git", "show", "--format=", "--name-only", commits[0].split("\t")[0]],
        cwd=server.vault, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.split()
    assert paths == ["recover.md"]
    assert not list((server.vault / ".ark" / "operations").glob("*.json"))
    assert save_manifest({
        "edited_content": (server.vault / "edited.md").read_text(),
        "recovered_content": (server.vault / "recover.md").read_text(),
        "agent_commit_paths": agent_path_groups(server),
        "incomplete_commits": sum("Incomplete turn" in c for c in commits),
        "remaining_operations": len(list((server.vault / ".ark/operations").glob("*.json"))),
    }) == {"edited_content": "user edit", "recovered_content": "safe", "agent_commit_paths": [["recover.md"]],
           "incomplete_commits": 1, "remaining_operations": 0}


def test_model_error_finishes_prior_writes_and_releases_ownership(start_serve, fake_model, save_manifest):
    def first_response(body):
        fake_model.status = 503
        return tool_call("mcp__ark-core__write", path="before-error.md", content="saved", mode="create")

    fake_model.script = [first_response]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)
    seen = turn(server, "error")
    assert any(event == "ark.error" for event, _ in seen)
    assert len(agent_commits(server)) == 1
    assert (server.vault / "before-error.md").read_text() == "saved"
    result = mcp(server, "write", {
        "path": "before-error.md", "content": "after", "mode": "overwrite", "host": "external-host",
    })
    assert not result.is_error
    assert not list((server.vault / ".ark" / "operations").glob("*.json"))
    assert save_manifest({
        "errors": sum(event == "ark.error" for event, _ in seen),
        "agent_commit_paths": agent_path_groups(server), "external_write_error": result.is_error,
        "final_content": (server.vault / "before-error.md").read_text(),
        "remaining_operations": len(list((server.vault / ".ark/operations").glob("*.json"))),
    }) == {"errors": 1, "agent_commit_paths": [["before-error.md"]], "external_write_error": False,
           "final_content": "after", "remaining_operations": 0}
