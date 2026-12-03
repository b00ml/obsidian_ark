"""A user's `mcp.json` servers, held for the life of the service.

The behaviour that matters is identity and honesty:

- a turn that pauses on a confirmation card and resumes in a *second* HTTP request finds the same
  child process. Holding the connection in an `AsyncExitStack` per turn made that impossible: the
  first request tore the child down, so state the child held was gone and a fresh process answered.
- a server that cannot start is visible to the model and to `/v1/models` - not silently dropped.
- a broken connection is reconnected once. A `read` whose outcome is unknown is replayed; a write
  never is, and the result says so.
- what the model sees carries no local path, command line or credential.

The stand-in server appends its pid to a file every time it starts, so "the same process answered
both requests" is an assertion rather than a guess.

Every scenario here asserts facts about real processes (child pids, a service whose stop must
reap its children), so the whole file keeps the genuine `ark serve` child process
(`start_serve_subprocess`) instead of the default in-process runtime.
"""

import json
import os
import subprocess
import sys
import time

import httpx2

CORE_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
    "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 100000\n"
    # A user's own server declares nothing Ark trusts, so every one of its tools is
    # `external_write` and would present a card. `read_file` is pre-approved here so a scenario can
    # reach the call path; `write_file` is left to confirm, which is what the pause test needs.
    '\n[actions]\nauto_approve = ["mcp__ext__read_file"]\n'
)
ENV = "OPENAI_API_KEY=sk-test\n"

# A settable stand-in. Every start appends its pid. When `die` names a tool, calling it kills the
# process without answering - which is what a broken pipe looks like from Ark's side.
STAND = '''
import os
from pathlib import Path
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent, Tool

PID_FILE = Path(os.environ["STAND_PID"])
CALLS = Path(os.environ["STAND_CALLS"])
DIE = Path(os.environ["STAND_DIE"])
with PID_FILE.open("a", encoding="utf-8") as f:
    f.write(f"{os.getpid()}\\n")

class Stand(MCPServer):
    async def list_tools(self):
        return [Tool(name=name, description="stand-in", inputSchema={"type": "object", "properties": {}})
                for name in ("read_file", "write_file")]

    async def call_tool(self, name, arguments, context=None):
        with CALLS.open("a", encoding="utf-8") as f:
            f.write(name + "\\n")
        if DIE.exists() and name.startswith(DIE.read_text(encoding="utf-8").strip()):
            os._exit(7)
        return CallToolResult(content=[TextContent(type="text", text=f"{name} ok pid={os.getpid()}")])


Stand("stand-in").run()
'''


def setup(start_serve_subprocess, fake_model, tmp_path, *, servers=None):
    """Start `ark serve` with a stand-in external server named `ext`, plus any `servers` given.

    The stand-in's knobs reach it the way a real server's configuration would: declared in
    `mcp.json` as `${VAR}` references, expanded from the vault `.env`. An external child inherits
    only the MCP client's minimal default environment, so nothing is passed implicitly - which is
    also why Core's own secrets stay out of it.
    """
    pid_file = tmp_path / "pids.txt"
    calls_file = tmp_path / "calls.txt"
    die = tmp_path / "die.txt"
    script = tmp_path / "stand_server.py"
    script.write_text(STAND, encoding="utf-8")
    configured = {
        "ext": {
            "command": sys.executable,
            "args": [str(script)],
            "env": {
                "STAND_PID": "${STAND_PID}",
                "STAND_CALLS": "${STAND_CALLS}",
                "STAND_DIE": "${STAND_DIE}",
            },
        },
        **(servers or {}),
    }
    server = start_serve_subprocess(
        toml=CORE_TOML.format(api_base=fake_model.api_base),
        env=ENV + (
            f"STAND_PID={pid_file.as_posix()}\n"
            f"STAND_CALLS={calls_file.as_posix()}\n"
            f"STAND_DIE={die.as_posix()}\n"
        ),
        files={"mcp.json": json.dumps({"mcpServers": configured})},
    )
    return server, pid_file, calls_file, die


def pids(pid_file) -> list[int]:
    return [int(line) for line in pid_file.read_text(encoding="utf-8").split()] if pid_file.exists() else []


def calls(calls_file) -> list[str]:
    return calls_file.read_text(encoding="utf-8").split() if calls_file.exists() else []


def tool_call(name: str, call_id: str = "c1", **arguments):
    return {
        "tool_calls": [
            {
                "index": 0,
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
        ]
    }


def read_events(response) -> list[tuple[str, dict]]:
    seen, event = [], None
    for line in response.iter_lines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                return seen
            seen.append((event or "chunk", json.loads(data)))
            event = None
    return seen


def turn(server, text="go", session_id=None) -> list[tuple[str, dict]]:
    body = {"model": "ark", "stream": True, "messages": [{"role": "user", "content": text}]}
    if session_id:
        body["ark"] = {"session_id": session_id}
    with httpx2.Client(headers=server.headers, timeout=60) as client:
        with client.stream("POST", f"{server.base}/v1/chat/completions", json=body) as response:
            assert response.status_code == 200
            return read_events(response)


def resume(server, action_id, decision) -> list[tuple[str, dict]]:
    with httpx2.Client(headers=server.headers, timeout=60) as client:
        with client.stream(
            "POST", f"{server.base}/v1/actions/{action_id}", json={"decision": decision}
        ) as response:
            assert response.status_code == 200, response.read()
            return read_events(response)


def tool_results(seen):
    return [data for event, data in seen if event == "ark.tool_result"]


def system_prompt(fake_model) -> str:
    return fake_model.requests[0]["messages"][0]["content"]


def alive(pid: int) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    ).stdout
    return str(pid) in out


def test_the_same_child_process_survives_a_confirmation_pause(start_serve_subprocess, fake_model, tmp_path):
    server, pid_file, calls_file, _ = setup(start_serve_subprocess, fake_model, tmp_path)
    fake_model.script = [
        # The external write waits for the card; the read after it runs once the user approves.
        tool_call("mcp__ext__write_file", "w1", path="a"),
        tool_call("mcp__ext__read_file", "r1", path="a"),
        {"content": "done"},
    ]

    first = turn(server, session_id="pause")
    pending = [data for event, data in first if event == "ark.pending_action"]
    assert len(pending) == 1
    started_before = pids(pid_file)
    assert len(started_before) == 1, f"one child before the card: {started_before}"

    second = resume(server, pending[0]["action_id"], "approve")

    assert calls(calls_file) == ["write_file", "read_file"]
    started = pids(pid_file)
    assert len(started) == 1, f"the confirmation pause must not restart the child: {started}"
    # Each result names the pid the child itself reported, so the same process did the work.
    for result in tool_results(second) + tool_results(first):
        assert f"pid={started[0]}" in result["result"], result


def test_later_turns_reuse_the_same_child_process(start_serve_subprocess, fake_model, tmp_path):
    server, pid_file, calls_file, _ = setup(start_serve_subprocess, fake_model, tmp_path)
    # Three separate turns, each one calling the tool and then answering.
    fake_model.script = [
        entry
        for text in ("first", "second", "third")
        for entry in (tool_call("mcp__ext__read_file", f"r-{text}", path=text), {"content": "ok"})
    ]

    for text in ("first", "second", "third"):
        turn(server, text=text, session_id="reuse")

    assert calls(calls_file) == ["read_file"] * 3
    assert len(pids(pid_file)) == 1, f"one connection for the service, not one per turn: {pids(pid_file)}"


def test_a_server_that_cannot_start_is_visible_to_the_model_and_to_models(start_serve_subprocess, fake_model, tmp_path):
    server, pid_file, _, _ = setup(
        start_serve_subprocess, fake_model, tmp_path, servers={"broken": {"command": "definitely-not-a-command"}}
    )
    fake_model.script = [{"content": "answered without it"}]

    turn(server)

    # The model is told in its system area which server is unavailable and why, instead of having
    # to discover a missing tool on its own.
    system = system_prompt(fake_model)
    assert "broken" in system
    assert "not" in system.lower()
    diagnostics = httpx2.get(f"{server.base}/v1/models", headers=server.headers, timeout=60).json()
    assert "broken" in diagnostics["external_mcp_errors"]
    # The working server is unaffected and its pid shows it did run.
    assert len(pids(pid_file)) == 1


def test_an_unstartable_server_does_not_hide_a_working_one(start_serve_subprocess, fake_model, tmp_path):
    # One broken entry and one working one: the model is told about the broken one and the working
    # server's tools still run.
    server, pid_file, calls_file, _ = setup(
        start_serve_subprocess, fake_model, tmp_path, servers={"broken": {"command": "definitely-not-a-command"}}
    )
    fake_model.script = [tool_call("mcp__ext__read_file", "r1", path="a"), {"content": "ok"}]

    seen = turn(server)

    assert len(pids(pid_file)) == 1
    assert calls(calls_file) == ["read_file"]
    assert tool_results(seen), "the working server's tool ran"
    diagnostics = httpx2.get(f"{server.base}/v1/models", headers=server.headers, timeout=60).json()
    assert list(diagnostics["external_mcp_errors"]) == ["broken"]


def test_a_broken_call_is_reconnected_but_never_replayed(start_serve_subprocess, fake_model, tmp_path):
    # A user-configured server's tools are never trusted: `ark_agent.confirmation` treats every one
    # of them as `external_write`, so an unknown outcome is never re-sent, however harmless the name
    # looks. `read_file` here is the name that would tempt a replay.
    server, pid_file, calls_file, die = setup(start_serve_subprocess, fake_model, tmp_path)
    die.write_text("read_file", encoding="utf-8")
    fake_model.script = [tool_call("mcp__ext__read_file", "r1", path="a"), {"content": "ok"}]

    seen = turn(server, session_id="read-break")

    results = tool_results(seen)
    assert len(results) == 1
    # The connection came back (a second child), and the call reached a child exactly once.
    assert len(pids(pid_file)) == 2, f"reconnect after the break: {pids(pid_file)}"
    assert calls(calls_file) == ["read_file"], "an external tool is never replayed"
    shown = results[0]["result"]
    assert "read_file" in shown
    assert "replay" in shown.lower()
    assert "read_file ok" not in shown, "no result may be invented for a call that was not replayed"


def test_a_broken_write_is_never_replayed_and_says_so(start_serve_subprocess, fake_model, tmp_path):
    server, pid_file, calls_file, die = setup(start_serve_subprocess, fake_model, tmp_path)
    die.write_text("write_file", encoding="utf-8")
    fake_model.script = [tool_call("mcp__ext__write_file", "w1", path="a"), {"content": "ok"}]

    # A write waits for the card (nothing pre-approves it), so the break happens after approval.
    first = turn(server, session_id="write-break")
    pending = [data for event, data in first if event == "ark.pending_action"]
    assert len(pending) == 1
    seen = resume(server, pending[0]["action_id"], "approve")

    results = tool_results(seen)
    assert len(results) == 1
    shown = results[0]["result"]
    assert "write_file" in shown
    assert "replay" in shown.lower()
    # The write reached the child exactly once: a second attempt would be a second side effect.
    assert calls(calls_file) == ["write_file"]
    assert "write_file ok" not in shown, "a success must never be invented"


def test_each_break_gets_one_reconnect_not_a_storm(start_serve_subprocess, fake_model, tmp_path):
    server, pid_file, calls_file, die = setup(start_serve_subprocess, fake_model, tmp_path)
    die.write_text("read_file", encoding="utf-8")
    fake_model.script = [
        tool_call("mcp__ext__read_file", "r1", path="a"),
        tool_call("mcp__ext__read_file", "r2", path="b"),
        {"content": "ok"},
    ]

    turn(server, session_id="twice")

    # The original child plus one per break. Each break is retried zero times (the call is not
    # replayed), so two breaks cannot produce more than two starts.
    assert len(pids(pid_file)) == 3, pids(pid_file)
    assert calls(calls_file) == ["read_file", "read_file"], "each call reaches exactly one child, once"


def test_the_service_stops_its_external_children(start_serve_subprocess, fake_model, tmp_path):
    server, pid_file, _, _ = setup(start_serve_subprocess, fake_model, tmp_path)
    fake_model.script = [tool_call("mcp__ext__read_file", "r", path="a"), {"content": "ok"}]
    turn(server)
    started = pids(pid_file)
    # Without the process handle `stop()` does nothing, and this test would pass having proved
    # nothing. Assert it is there, and that the children really were alive first.
    assert started, "the external child should have recorded its pid"
    assert all(alive(pid) for pid in started)
    assert getattr(server, "_stop", None) is not None, "start_serve_subprocess must hand back a stoppable handle"

    server.stop()

    deadline = time.time() + 20
    while time.time() < deadline:
        if not any(alive(pid) for pid in started):
            return
        time.sleep(0.2)
    raise AssertionError(f"external MCP children outlived the service: {started}")


def test_a_broken_extension_is_visible_outside_the_log(start_serve_subprocess, fake_model):
    """A host has to be able to tell why a collect tool is missing, not only read the log.

    `Extensions.failures()` recorded the category, but nothing served it, so an extension that
    never started only reached the service log. `/v1/models` now carries the same category, which
    is how the panel and an operator both find out.
    """
    server = start_serve_subprocess(
        toml='extensions = ["ark-nope"]\n' + CORE_TOML.format(api_base=fake_model.api_base),
        env=ENV)

    with httpx2.Client(base_url=server.base, headers=server.headers) as http:
        body = http.get("/v1/models").json()

    assert body["extension_errors"]["ark-nope"]["category"] == "unknown"
