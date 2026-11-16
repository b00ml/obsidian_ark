"""Plugin contracts exercised through the real service and MCP transport."""

import json
import subprocess

import httpx
from test_confirmation import CORE_TOML, ENV, tool_call

from test_operation_isolation_serve import mcp, turn


TASK = """---
id: task-one
title: Read the contract
status: doing
due_at: '2026-11-17T09:00:00+08:00'
parent: null
custom: keep
---
Handwritten description.
"""


def test_enabled_tasks_are_shared_readonly_without_model_and_disappear_on_restart(start_serve):
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files={
        "Ark 工作区/tasks/one.md": TASK,
        "Ark 工作区/tasks/context.md": "Generated context, not a task.",
        "Ark 工作区/tasks/settings.md": "---\ncolour: blue\n---\n",
        "Ark 工作区/tasks/broken.md": "---\nid: broken\ntitle: Invalid\nstatus: waiting\n---\n",
    })
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        response = http.get("/v1/plugins")
        assert response.status_code == 200
        plugin = next(p for p in response.json()["plugins"] if p["name"] == "tasks")
        assert plugin["state"] == "enabled" and plugin["version"]
        assert plugin["trusted"] is True
        assert http.get("/v1/sessions").status_code == 200
        assert http.get(plugin["view"]).status_code == 200
        assert http.get("/v1/plugins/tasks/assets/backend.py").status_code == 404
        before = subprocess.check_output(["git", "log", "--format=%H"], cwd=server.vault)
        records = http.get("/v1/plugins/tasks/tasks").json()
        assert [(t["id"], t["title"], t["status"], t["body"]) for t in records["tasks"]] == [
            ("task-one", "Read the contract", "doing", "Handwritten description.\n")
        ]
        assert records["tasks"][0]["due_at"] == "2026-11-17T09:00:00+08:00"
        assert [p["path"] for p in records["problems"]] == ["Ark 工作区/tasks/broken.md"]
        external = mcp(server, "tasks_list_tasks", {})
        assert not external.is_error
        assert json.loads(external.content[0].text) == records
        assert subprocess.check_output(["git", "log", "--format=%H"], cwd=server.vault) == before
        assert (server.vault / "Ark 工作区/tasks/one.md").read_text(encoding="utf-8") == TASK
        config = server.vault / "ark.toml"
        config.write_text(config.read_text(encoding="utf-8").replace('["tasks"]', '[]'), encoding="utf-8")
    server.restart()
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        plugin = next(p for p in http.get("/v1/plugins").json()["plugins"] if p["name"] == "tasks")
        assert plugin["state"] == "disabled" and plugin["view"] is None
        assert http.get("/v1/plugins/tasks/tasks").status_code == 404
        assert http.get("/v1/plugins/tasks/assets/view.js").status_code == 404
    assert mcp(server, "tasks_list_tasks", {}).is_error
    assert (server.vault / "Ark 工作区/tasks/one.md").read_text(encoding="utf-8") == TASK


def test_plugin_security_and_current_markdown_validation(start_serve):
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\ndata_dir = "Workspace"\n', files={
        "Workspace/tasks/one.md": TASK,
        "Workspace/tasks/unquoted.md": TASK.replace("task-one", "unquoted").replace("'2026-11-17T09:00:00+08:00'", "2026-11-17T09:00:00+08:00"),
        "Workspace/tasks/offset.md": TASK.replace("task-one", "bad-offset").replace("+08:00", ""),
        "Workspace/tasks/parent.md": TASK.replace("task-one", "bad-parent").replace("parent: null", "parent: missing"),
        "Workspace/tasks/cycle.md": TASK.replace("task-one", "cycle").replace("parent: null", "parent: cycle"),
    })
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        for path in ("/v1/plugins", "/v1/plugins/tasks/tasks", "/v1/plugins/tasks/assets/view.js"):
            assert httpx.get(server.base + path).status_code == 401
            assert http.get(path, headers={"Host": "evil.example"}).status_code == 421
            assert http.get(path, headers={"Origin": "https://evil.example"}).status_code == 403
            assert http.get(path, headers={"Origin": "app://obsidian.md"}).status_code == 200
        result = http.get("/v1/plugins/tasks/tasks").json()
        assert [t["id"] for t in result["tasks"]] == ["task-one", "unquoted"]
        assert len(result["problems"]) == 3
        target = server.vault / "Workspace/tasks/one.md"
        target.write_text(TASK.replace("status: doing", "status: done"), encoding="utf-8")
        assert http.get("/v1/plugins/tasks/tasks").json()["tasks"][0]["status"] == "done"
        duplicate = server.vault / "Workspace/tasks/duplicate.md"
        duplicate.write_text(TASK, encoding="utf-8")
        assert [t["id"] for t in http.get("/v1/plugins/tasks/tasks").json()["tasks"]] == ["unquoted"]


def test_agent_calls_same_tasks_tool_and_reading_uses_no_model(start_serve, fake_model):
    fake_model.script = [tool_call("mcp__ark-core__tasks_list_tasks"), {"content": "Read task-one"}]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base) + '\n[plugins]\nenabled=["tasks"]\n',
                         env=ENV, files={"Ark 工作区/tasks/one.md": TASK})
    assert "task-one" in mcp(server, "tasks_list_tasks", {}).content[0].text
    assert fake_model.requests == []
    seen = turn(server, "tasks-chat")
    names = {tool["function"]["name"] for tool in fake_model.requests[0]["tools"]}
    assert "mcp__ark-core__tasks_list_tasks" in names
    result = next(data for event, data in seen if event == "ark.tool_result")
    assert "task-one" in result["result"]


def test_user_plugin_discovery_failure_rollback_and_cli(start_serve, tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    plugins = home / ".ark/plugins"
    for name, code in {
        "disabled": "raise RuntimeError('disabled code executed')",
        "broken": """def setup(ctx):
    def answer() -> str:
        return 'should have been disposed'
    ctx.tools('answer', answer, description='probe')
    ctx.http('/probe', lambda request: {'leaked': True})
    ctx.tools('answer', answer, description='duplicate')
""",
        "incompatible": "raise RuntimeError('incompatible code executed')",
        "healthy": """def setup(ctx):
    def answer() -> str:
        return 'healthy'
    ctx.tools('answer', answer, description='probe', readonly=True)
""",
        "tasks": "raise RuntimeError('duplicate code executed')",
        "malformed": "raise RuntimeError('malformed code executed')",
    }.items():
        directory = plugins / name
        directory.mkdir(parents=True)
        directory.joinpath("backend.py").write_text(code, encoding="utf-8")
        directory.joinpath("ark-plugin.toml").write_text(
            f'name="{name}"\nversion="0.1.0"\nrequires_ark="{"99" if name == "incompatible" else "0.1"}"\nbackend="backend.py:setup"\n',
            encoding="utf-8",
        )
        if name == "malformed":
            directory.joinpath("ark-plugin.toml").write_text(
                'name="malformed"\nversion="0.1.0"\nrequires_ark="0.1"\nbackend=123\n', encoding="utf-8")
    server = start_serve(toml='\n[plugins]\nenabled=["tasks","broken","healthy","incompatible","missing"]\n')
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        states = {p["name"]: p for p in http.get("/v1/plugins").json()["plugins"]}
        assert states["disabled"]["state"] == "disabled"
        assert states["healthy"]["state"] == "enabled"
        assert all(states[name]["state"] == "error" for name in ("tasks", "broken", "incompatible", "missing", "malformed"))
        assert "duplicate" in states["tasks"]["error"]
        assert "conflict" in states["broken"]["error"]
        assert http.get("/v1/plugins/broken/probe").status_code == 404
    assert mcp(server, "broken_answer", {}).is_error
    assert mcp(server, "healthy_answer", {}).content[0].text == "healthy"
    assert mcp(server, "read", {"path": "note.md"}).content[0].text.endswith("# note\n")
    import sys
    output = subprocess.check_output([sys.executable, "-m", "ark_core", "plugins", "--config", str(server.vault / "ark.toml")], text=True)
    assert "process permissions" in output and "disabled" in output and "duplicate plugin name" in output
