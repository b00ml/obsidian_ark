"""Tool timeouts, unknown results and interrupted turns, over a real `ark serve`.

Besides success, a tool call can end three ways: it never ran, it proved it failed, or nobody
knows whether it took effect. The third one must never turn into a silent replay. A vault write
is answered with what the operation already recorded plus an instruction to read the real file
first; an outside write stops the turn so a person can verify it in the target system. A turn
whose stream is cut mid-flight still collapses the writes it made into one reversible snapshot,
named in the session record and in the trace together with the reason it stopped.

The fault seams are the documented ones: a controllable fake stdio MCP server (`create_fake_server`
with per-tool sleeps), a user plugin in a temporary HOME whose tools declare their own side effect
and can stall after writing, and `FakeModel` scripting the tool calls.
"""

import json
import subprocess
import sys
import time

from ark_testkit.fake_mcp_server import create_fake_server
from test_confirmation import CORE_TOML, ENV, chat, events, run_turn, tool_call, tool_calls


def start_with_ext(start_serve, fake_model, tmp_path, tools, sleep=None, toml_extra=""):
    """Start `ark serve` with a fake external MCP server `ext` whose tools may sleep.

    A user-configured server's own metadata is never trusted, so every tool it publishes counts
    as an outside write and needs the `auto_approve` entry added here.
    """
    call_log = tmp_path / "calls.jsonl"
    script = tmp_path / "fake_server.py"
    script.write_text(create_fake_server(call_log, list(tools), sleep=sleep), encoding="utf-8")
    mcp_json = {"mcpServers": {"ext": {"command": sys.executable, "args": [str(script)]}}}
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base)
        + '\n[actions]\nauto_approve = ["mcp__ext__*"]\n'
        + toml_extra,
        env=ENV,
        files={"mcp.json": json.dumps(mcp_json)},
    )
    return server, call_log


def ext_calls(call_log) -> list[dict]:
    if not call_log.exists():
        return []
    return json.loads(call_log.read_text(encoding="utf-8"))


def results(seen) -> list[dict]:
    return [data for event, data in seen if event == "ark.tool_result"]


def errors(seen) -> list[dict]:
    return [data for event, data in seen if event == "ark.error"]


def tool_messages(request) -> list[str]:
    return [m["content"] for m in request["messages"] if m.get("role") == "tool"]


def session_id_of(seen) -> str:
    return next(data["session_id"] for event, data in seen if event == "ark.session")


def session_turn(server, session_id, timeout=30) -> dict:
    """The stored turn for `session_id`, waited for: a cut stream closes its turn a moment later."""
    path = server.vault / ".ark" / "sessions" / f"{session_id}.json"
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists():
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("turns"):
                return record["turns"][-1]
        time.sleep(0.2)
    raise AssertionError(f"no turn was stored for {session_id}")


def traces(server) -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8"))
            for path in sorted((server.vault / ".ark" / "traces").rglob("*.json"))]


def install_plugin(tmp_path, monkeypatch, name, code):
    """Write a user plugin into a temporary HOME, discovered exactly like a real one."""
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    directory = home / ".ark" / "plugins" / name
    directory.mkdir(parents=True)
    directory.joinpath("backend.py").write_text(code, encoding="utf-8")
    directory.joinpath("ark-plugin.toml").write_text(
        f'name="{name}"\nversion="0.1.0"\nrequires_ark="0.1"\nbackend="backend.py:setup"\n',
        encoding="utf-8",
    )


SLOW_READ_PLUGIN = '''
import asyncio


def setup(ctx):
    async def scan():
        await asyncio.sleep(5)
        return "scanned"

    ctx.tools("scan", scan, description="Search slowly, writing nothing", side_effect="read")
'''

SLOW_VAULT_WRITE_PLUGIN = '''
import asyncio


def setup(ctx):
    async def write():
        await ctx.vault.write("note.md", "partial")
        await asyncio.sleep(5)
        return "wrote note.md"

    ctx.tools("write", write, description="Write a note, then keep working", side_effect="vault_write")
'''


def test_a_read_that_times_out_is_diagnosable_and_safe_to_ask_again(start_serve, fake_model, tmp_path, monkeypatch):
    """A read nobody waits for any longer says so, and the turn goes on: reads are repeatable."""
    install_plugin(tmp_path, monkeypatch, "slowread", SLOW_READ_PLUGIN)
    fake_model.script = [tool_call("mcp__ark-core__slowread_scan"), {"content": "done"}]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base)
        + '\n[agent]\ntool_timeout_seconds = 1\n\n[plugins]\nenabled = ["slowread"]\n',
        env=ENV,
    )

    seen = run_turn(server)

    (result,) = results(seen)
    assert result["state"] == "indeterminate"
    assert result["ok"] is False
    assert "超时" in result["result"] and "slowread_scan" in result["result"]
    assert errors(seen) == []  # a read changes nothing, so a timeout is not a reason to stop
    # The turn continued: the model was asked again, carrying the diagnosis as the tool message.
    assert len(fake_model.requests) == 2
    assert tool_messages(fake_model.requests[1]) == [result["result"]]
    turn = session_turn(server, session_id_of(seen))
    assert turn["stop_reason"] == "completed" and turn["commit"] is None
    assert turn["indeterminate"] == ["mcp__ark-core__slowread_scan"]


def test_a_proved_tool_failure_is_not_confused_with_an_unknown_result(start_serve, fake_model):
    """A tool that ran and reported an error is a failure, not an unknown outcome."""
    fake_model.script = [tool_call("mcp__ark-core__read", path="missing.md"), {"content": "ok"}]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)

    seen = run_turn(server)

    (result,) = results(seen)
    assert result["state"] == "failed"
    assert result["ok"] is False  # the panel colours a proved failure red
    assert "not found" in result["result"]
    assert errors(seen) == []
    assert len(fake_model.requests) == 2  # the turn went on


def test_a_vault_write_with_an_unknown_result_is_not_replayed_and_points_at_the_file(
    start_serve, fake_model, tmp_path, monkeypatch
):
    """The write may or may not have landed. Say what was seen, say what that does not prove,
    and send the model to read the real file instead of writing again."""
    install_plugin(tmp_path, monkeypatch, "slowwrite", SLOW_VAULT_WRITE_PLUGIN)
    fake_model.script = [tool_call("mcp__ark-core__slowwrite_write"), {"content": "checking the file"}]
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base)
        + '\n[agent]\ntool_timeout_seconds = 1\n\n[plugins]\nenabled = ["slowwrite"]\n',
        env=ENV,
    )

    seen = run_turn(server)

    (result,) = results(seen)
    assert result["state"] == "indeterminate"
    written = "Ark 工作区/slowwrite/note.md"
    assert written in result["result"]
    # The boundary is spelled out: a path observation is neither a finished operation nor proof
    # that the work that was running has stopped.
    assert "不证明整项操作已完整完成" in result["result"]
    assert "已停止" in result["result"]
    assert "read" in result["result"]
    # Not replayed: exactly the one call the model asked for.
    assert [data["tool"] for event, data in seen if event == "ark.tool_call"] == ["mcp__ark-core__slowwrite_write"]
    assert len(fake_model.requests) == 2
    assert "checking the file" in "".join(
        delta.get("content", "") for event, data in seen if event == "chunk"
        for delta in [data["choices"][0]["delta"]]
    )
    # What the operation did write is kept, and lands as the turn's one reversible snapshot.
    assert (server.vault / written).read_text(encoding="utf-8") == "partial"
    turn = session_turn(server, session_id_of(seen))
    assert turn["stop_reason"] == "completed" and turn["commit"]
    assert turn["indeterminate"] == ["mcp__ark-core__slowwrite_write"]  # the doubt stays on record
    subjects = subprocess.run(
        ["git", "log", "--format=%s"], cwd=server.vault, capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout
    assert sum("ark(ark-agent)" in line for line in subjects.splitlines()) == 1


def test_an_outside_write_with_an_unknown_result_stops_the_turn_and_is_never_resent(
    start_serve, fake_model, tmp_path
):
    """Nobody can tell whether the outside system acted, so nothing else happens this turn."""
    fake_model.script = [
        tool_calls(
            ("mcp__ext__write_file", "c1", {"path": "outside.md"}),
            ("mcp__ark-core__write", "c2", {"path": "second.md", "content": "B", "mode": "create"}),
        ),
        {"content": "should never be asked for"},
    ]
    server, call_log = start_with_ext(
        start_serve, fake_model, tmp_path, ["write_file"], sleep={"write_file": 5},
        toml_extra="\n[agent]\ntool_timeout_seconds = 1\n",
    )

    seen = run_turn(server)

    (result,) = results(seen)
    assert result["tool"] == "mcp__ext__write_file" and result["state"] == "indeterminate"
    assert "核实" in result["result"]
    (error,) = errors(seen)
    assert error["code"] == "tool_indeterminate"
    # No further model call, no further tool call, and no second attempt at the outside write.
    assert len(fake_model.requests) == 1
    assert [call["tool"] for call in ext_calls(call_log)] == ["write_file"]
    assert not (server.vault / "second.md").exists()
    turn = session_turn(server, session_id_of(seen))
    assert turn["stop_reason"] == "tool_indeterminate"
    # The trace shows the same thing: the unknown call, and the one that never ran.
    (doc,) = traces(server)
    assert doc["stop_reason"] == "tool_indeterminate"
    assert [(call["tool"], call["state"]) for call in doc["steps"][0]["tool_calls"]] == [
        ("mcp__ext__write_file", "indeterminate"),
        ("mcp__ark-core__write", None),
    ]


def test_a_cut_stream_still_collapses_its_writes_into_one_snapshot(start_serve, fake_model):
    """The panel is closed mid-answer: what was written stays, as one snapshot anyone can undo."""
    def answer_after_release(body):
        fake_model.release.wait(timeout=20)
        return {"content": "too late"}

    fake_model.script = [
        tool_calls(
            ("mcp__ark-core__write", "c1", {"path": "a.md", "content": "A", "mode": "create"}),
            ("mcp__ark-core__write", "c2", {"path": "b.md", "content": "B", "mode": "create"}),
        ),
        answer_after_release,
    ]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)

    done = []
    client, ctx = chat(server, "go", session_id="cut")
    with client, ctx as response:
        for event, data in events(response):
            if event == "ark.tool_result":
                done.append(data["tool"])
                if len(done) == 2:
                    break  # the reader goes away mid-turn, exactly like a closed panel
    fake_model.release.set()

    turn = session_turn(server, "cut")
    assert turn["stop_reason"] == "cancelled"
    assert turn["commit"]
    commits = subprocess.run(
        ["git", "log", "--format=%H%x09%s"], cwd=server.vault, capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout.splitlines()
    agent_commits = [line for line in commits if "\tark(ark-agent)" in line]
    assert len(agent_commits) == 1
    paths = subprocess.run(
        ["git", "show", "--format=", "--name-only", agent_commits[0].split("\t")[0]],
        cwd=server.vault, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.split()
    assert sorted(paths) == ["a.md", "b.md"]
    (doc,) = traces(server)
    assert doc["stop_reason"] == "cancelled"
    assert doc["outcome"]["commit"] == turn["commit"] and doc["outcome"]["files"] == 2
