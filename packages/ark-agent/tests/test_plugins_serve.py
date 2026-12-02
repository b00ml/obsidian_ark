"""Plugin contracts exercised through the real service and MCP transport."""

import json
import re
import subprocess

import httpx
from test_confirmation import CORE_TOML, ENV, tool_call

from test_operation_isolation_serve import mcp, turn


TASK = """---
id: task-one
title: Read the contract
status: doing
due_at: '2099-01-02T09:00:00+08:00'
parent: null
custom: keep
---
Handwritten description.
"""


def test_enabled_tasks_are_shared_readonly_without_model_and_disappear_on_restart(start_serve, save_manifest):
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
        enabled = {"state": plugin["state"], "view": plugin["view"], "trusted": plugin["trusted"]}
        statuses = {"catalog": response.status_code, "sessions": http.get("/v1/sessions").status_code,
                    "asset": http.get(plugin["view"]).status_code,
                    "undeclared_asset": http.get("/v1/plugins/tasks/assets/backend.py").status_code}
        before = subprocess.check_output(["git", "log", "--format=%H"], cwd=server.vault)
        records = http.get("/v1/plugins/tasks/tasks").json()
        assert [(t["id"], t["title"], t["status"], t["body"]) for t in records["tasks"]] == [
            ("task-one", "Read the contract", "doing", "Handwritten description.\n")
        ]
        assert records["tasks"][0]["due_at"] == "2099-01-02T09:00:00+08:00"
        assert [p["path"] for p in records["problems"]] == ["Ark 工作区/tasks/broken.md"]
        external = mcp(server, "tasks_list_tasks", {})
        assert not external.is_error
        assert json.loads(external.content[0].text) == records
        history_unchanged = subprocess.check_output(["git", "log", "--format=%H"], cwd=server.vault) == before
        assert history_unchanged
        assert (server.vault / "Ark 工作区/tasks/one.md").read_text(encoding="utf-8") == TASK
        config = server.vault / "ark.toml"
        config.write_text(config.read_text(encoding="utf-8").replace('["tasks"]', '[]'), encoding="utf-8")
    server.restart()
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        plugin = next(p for p in http.get("/v1/plugins").json()["plugins"] if p["name"] == "tasks")
        assert plugin["state"] == "disabled" and plugin["view"] is None
        disabled_statuses = {"tasks": http.get("/v1/plugins/tasks/tasks").status_code,
                             "asset": http.get("/v1/plugins/tasks/assets/view.js").status_code}
    disabled_mcp = mcp(server, "tasks_list_tasks", {})
    assert (server.vault / "Ark 工作区/tasks/one.md").read_text(encoding="utf-8") == TASK
    assert save_manifest({
        "enabled": enabled, "http": statuses,
        "tasks": [{key: task[key] for key in ("id", "title", "status", "body", "due_at")} for task in records["tasks"]],
        "problem_paths": [p["path"] for p in records["problems"]],
        "mcp_matches_http": json.loads(external.content[0].text) == records,
        "history_unchanged": history_unchanged,
        "source_unchanged": (server.vault / "Ark 工作区/tasks/one.md").read_text(encoding="utf-8") == TASK,
        "disabled": {"state": plugin["state"], "view": plugin["view"],
                     "http": disabled_statuses, "mcp_error": disabled_mcp.is_error},
    }) == {
        "enabled": {"state": "enabled", "view": "/v1/plugins/tasks/assets/view.js", "trusted": True},
        "http": {"catalog": 200, "sessions": 200, "asset": 200, "undeclared_asset": 404},
        "tasks": [{"id": "task-one", "title": "Read the contract", "status": "doing",
                   "body": "Handwritten description.\n", "due_at": "2099-01-02T09:00:00+08:00"}],
        "problem_paths": ["Ark 工作区/tasks/broken.md"], "mcp_matches_http": True,
        "history_unchanged": True, "source_unchanged": True,
        "disabled": {"state": "disabled", "view": None, "http": {"tasks": 404, "asset": 404}, "mcp_error": True},
    }


def test_plugin_security_and_current_markdown_validation(start_serve, save_manifest):
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\ndata_dir = "Workspace"\n', files={
        "Workspace/tasks/one.md": TASK,
        "Workspace/tasks/unquoted.md": TASK.replace("task-one", "unquoted").replace("'2099-01-02T09:00:00+08:00'", "2099-01-02T09:00:00+08:00"),
        "Workspace/tasks/offset.md": TASK.replace("task-one", "bad-offset").replace("+08:00", ""),
        "Workspace/tasks/parent.md": TASK.replace("task-one", "bad-parent").replace("parent: null", "parent: missing"),
        "Workspace/tasks/cycle.md": TASK.replace("task-one", "cycle").replace("parent: null", "parent: cycle"),
    })
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        security = {}
        for path in ("/v1/plugins", "/v1/plugins/tasks/tasks", "/v1/plugins/tasks/assets/view.js"):
            security[path] = [httpx.get(server.base + path).status_code,
                              http.get(path, headers={"Host": "evil.example"}).status_code,
                              http.get(path, headers={"Origin": "https://evil.example"}).status_code,
                              http.get(path, headers={"Origin": "app://obsidian.md"}).status_code]
        result = http.get("/v1/plugins/tasks/tasks").json()
        assert [t["id"] for t in result["tasks"]] == ["task-one", "unquoted"]
        assert len(result["problems"]) == 3
        target = server.vault / "Workspace/tasks/one.md"
        target.write_text(TASK.replace("status: doing", "status: done"), encoding="utf-8")
        edited_status = http.get("/v1/plugins/tasks/tasks").json()["tasks"][0]["status"]
        duplicate = server.vault / "Workspace/tasks/duplicate.md"
        duplicate.write_text(TASK, encoding="utf-8")
        after_duplicate = http.get("/v1/plugins/tasks/tasks").json()
    assert save_manifest({
        "security_no_auth_host_origin_obsidian": security,
        "initial_task_ids": [t["id"] for t in result["tasks"]],
        "problem_paths": sorted(p["path"] for p in result["problems"]),
        "edited_status": edited_status, "after_duplicate_ids": [t["id"] for t in after_duplicate["tasks"]],
    }) == {
        "security_no_auth_host_origin_obsidian": {
            "/v1/plugins": [401, 421, 403, 200], "/v1/plugins/tasks/tasks": [401, 421, 403, 200],
            "/v1/plugins/tasks/assets/view.js": [401, 421, 403, 200]},
        "initial_task_ids": ["task-one", "unquoted"],
        "problem_paths": ["Workspace/tasks/cycle.md", "Workspace/tasks/offset.md", "Workspace/tasks/parent.md"],
        "edited_status": "done", "after_duplicate_ids": ["unquoted"],
    }


def test_agent_calls_same_tasks_tool_and_reading_uses_no_model(start_serve, fake_model, save_manifest):
    fake_model.script = [tool_call("mcp__ark-core__tasks_list_tasks"), {"content": "Read task-one"}]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base) + '\n[plugins]\nenabled=["tasks"]\n',
                         env=ENV, files={"Ark 工作区/tasks/one.md": TASK})
    external = mcp(server, "tasks_list_tasks", {})
    external_records = json.loads(external.content[0].text)
    calls_before_chat = len(fake_model.requests)
    assert fake_model.requests == []
    seen = turn(server, "tasks-chat")
    names = {tool["function"]["name"] for tool in fake_model.requests[0]["tools"]}
    assert "mcp__ark-core__tasks_list_tasks" in names
    result = next(data for event, data in seen if event == "ark.tool_result")
    assert "task-one" in result["result"]
    assert save_manifest({
        "external_task_ids": [t["id"] for t in external_records["tasks"]], "model_calls_before_chat": calls_before_chat,
        "agent_publishes_tasks_tool": "mcp__ark-core__tasks_list_tasks" in names,
        "agent_tool": result["tool"], "agent_matches_mcp": json.loads(result["result"]) == external_records,
    }) == {"external_task_ids": ["task-one"], "model_calls_before_chat": 0, "agent_publishes_tasks_tool": True,
           "agent_tool": "mcp__ark-core__tasks_list_tasks", "agent_matches_mcp": True}


def test_serve_startup_logs_a_plugin_summary_line(start_serve, save_manifest):
    """Story 2: `ark serve` reports the plugin state at startup - one plain line with the
    discovered plugins, the enabled list and a failure summary, next to the same facts in
    /v1/plugins, `ark plugins` and the settings page."""
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks", "ghost"]\n')
    text = server.log.read_text(errors="replace")
    lines = [line for line in text.splitlines() if line.lstrip().startswith("plugins:")]
    assert lines, text
    line = lines[0]
    assert "discovered" in line and "tasks" in line
    assert "enabled" in line and "ghost" in line
    assert "enabled plugin not found" in line  # the failure summary names the reason
    # Retro guardrail: the line carries the code identity - which code this process runs -
    # so a stale long-lived process can no longer be mistaken for the deployed one.
    assert re.search(r"\bcode ([0-9a-f]{7}|unknown)\b", line), line

    assert save_manifest({
        "summary_line": line.strip()[:200],
        "tasks_enabled": "enabled" in line,
        "ghost_reason": "enabled plugin not found" in line,
    }) == {
        "summary_line": line.strip()[:200],
        "tasks_enabled": True,
        "ghost_reason": True,
    }


def test_user_plugin_discovery_failure_rollback_and_cli(start_serve, tmp_path, monkeypatch, save_manifest):
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    plugins = home / ".ark/plugins"
    for name, code in {
        "disabled": "raise RuntimeError('disabled code executed')",
        "broken": """def setup(ctx):
    def answer() -> str:
        return 'should have been disposed'
    ctx.tools('answer', answer, description='probe', side_effect='read')
    ctx.http('/probe', lambda request: {'leaked': True})
    ctx.tools('answer', answer, description='duplicate', side_effect='read')
""",
        "incompatible": "raise RuntimeError('incompatible code executed')",
        "healthy": """def setup(ctx):
    def answer() -> str:
        return 'healthy'
    ctx.tools('answer', answer, description='probe', side_effect='read')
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
        rollback_route_status = http.get("/v1/plugins/broken/probe").status_code
    broken = mcp(server, "broken_answer", {})
    healthy = mcp(server, "healthy_answer", {})
    note = mcp(server, "read", {"path": "note.md"})
    import sys
    output = subprocess.check_output([sys.executable, "-m", "ark_core", "plugins", "--config", str(server.vault / "ark.toml")], text=True, encoding="utf-8")
    assert "process permissions" in output and "disabled" in output and "duplicate plugin name" in output
    assert save_manifest({
        "states": {name: p["state"] for name, p in states.items()},
        "duplicate_name_error": "duplicate" in states["tasks"]["error"],
        "tool_conflict_error": "conflict" in states["broken"]["error"],
        "rollback_route_status": rollback_route_status, "rollback_tool_error": broken.is_error,
        "healthy_answer": healthy.content[0].text, "base_note_readable": note.content[0].text.endswith("# note\n"),
        "cli": {"trust_notice": "process permissions" in output, "disabled": "disabled" in output,
                "duplicate_name": "duplicate plugin name" in output},
    }) == {
        "states": {"disabled": "disabled", "healthy": "enabled", "collect": "disabled",
                   "gardener": "disabled",
                   "tasks": "error", "broken": "error",
                   "incompatible": "error", "missing": "error", "malformed": "error"},
        "duplicate_name_error": True, "tool_conflict_error": True, "rollback_route_status": 404,
        "rollback_tool_error": True, "healthy_answer": "healthy", "base_note_readable": True,
        "cli": {"trust_notice": True, "disabled": True, "duplicate_name": True},
    }


def test_plugin_assets_disable_http_caching(start_serve):
    """Plugin frontend assets carry `Cache-Control: no-store` on both response branches.

    Obsidian's embedded Chromium otherwise heuristically caches `/v1/plugins/<name>/assets/view.js`
    across plugin reloads and executes stale code. `tasks` serves through `Response` (with its
    Unicode preamble) while `gardener` serves through `FileResponse`, so both branches are pinned.
    """
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks", "gardener"]\n')
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        for name in ("tasks", "gardener"):
            response = http.get(f"/v1/plugins/{name}/assets/view.js")
            assert response.status_code == 200
            assert response.headers.get("cache-control") == "no-store", (
                f"{name} asset missed Cache-Control: no-store ({response.headers.get('cache-control')!r})"
            )
