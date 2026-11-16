"""Plugin-declared settings: public read/write API, Markdown roundtrip, undo and revocation.

All scenarios run a real `ark serve`; the probe plugins load through real discovery and
setup (fake home `~/.ark/plugins`, as the wallbuster fixture does). Snapshots are observed
through public `history`/`undo` and plain git; settings data is a plain note in the
plugin's own data directory.
"""

import httpx
from test_tasks_create_serve import commits, touched_files
from test_operation_isolation_serve import mcp

NOTE = "Ark 工作区/settingsprobe/settings.md"

SETTINGSPROBE_BACKEND = '''def setup(ctx):
    ctx.settings({
        "label": {"type": "string", "default": "hello", "description": "Greeting label used by the probe."},
        "interval": {"type": "number", "default": 10, "description": "Minutes between probe scans."},
        "flag": {"type": "boolean", "default": False, "description": "Run the probe loudly."},
    })
'''

LATE_FAIL_BACKEND = '''def setup(ctx):
    ctx.settings({"late": {"type": "string", "default": "", "description": "Declared before the failure."}})
    raise RuntimeError("failed after declaring settings")
'''

BAD_DECL_BACKEND = '''def setup(ctx):
    ctx.settings({"bad": {"type": "float", "default": 1.5, "description": "Unsupported type."}})
'''


def plugin_home(tmp_path, monkeypatch, plugins):
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    for name, code in plugins.items():
        directory = home / ".ark" / "plugins" / name
        directory.mkdir(parents=True)
        (directory / "backend.py").write_text(code, encoding="utf-8")
        (directory / "ark-plugin.toml").write_text(
            f'name = "{name}"\nversion = "0.1.0"\nrequires_ark = "0.1"\nbackend = "backend.py:setup"\n',
            encoding="utf-8",
        )


def note_text(server):
    return (server.vault / NOTE).read_text(encoding="utf-8")


def test_settings_roundtrip_read_save_undo_restart(start_serve, save_manifest, tmp_path, monkeypatch):
    plugin_home(tmp_path, monkeypatch, {"settingsprobe": SETTINGSPROBE_BACKEND})
    server = start_serve(toml='\n[plugins]\nenabled = ["settingsprobe", "tasks"]\n')
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        # Reading without a settings note answers every declared key with its default,
        # and a read never writes.
        before = commits(server)
        initial = http.get("/v1/plugins/settingsprobe/settings")
        assert initial.status_code == 200
        state = initial.json()
        assert state["settings"] == {"label": "hello", "interval": 10, "flag": False}
        assert [d["key"] for d in state["declarations"]] == ["label", "interval", "flag"]
        assert {d["type"] for d in state["declarations"]} == {"string", "number", "boolean"}
        assert all(d["description"] for d in state["declarations"])
        assert state["note"] is None and commits(server) == before
        assert httpx.get(server.base + "/v1/plugins/settingsprobe/settings").status_code == 401

        # tasks declares nothing, so it has no settings API and no invented switches.
        assert http.get("/v1/plugins/tasks/settings").status_code == 404

        # Saving goes through one plugin operation: one snapshot of the settings note.
        saved = http.put("/v1/plugins/settingsprobe/settings", json={"interval": 5})
        assert saved.status_code == 200, saved.text
        state = saved.json()
        assert state["settings"] == {"label": "hello", "interval": 5, "flag": False}
        assert state["note"] == NOTE
        text = note_text(server)
        assert text.startswith("---\n") and "interval: 5" in text and text.endswith("---\n")
        snapshots = commits(server, "plugin:settingsprobe")  # newest first
        assert len(snapshots) == 1 and touched_files(server, snapshots[0][0]) == [NOTE]
        rows = mcp(server, "history", {"source": "plugin:settingsprobe"}).content[0].text
        assert snapshots[0][0][:8] in rows

        # A save that changes nothing writes nothing.
        noop = http.put("/v1/plugins/settingsprobe/settings", json={"interval": 5})
        assert noop.status_code == 200 and noop.json()["settings"]["interval"] == 5
        assert commits(server, "plugin:settingsprobe") == snapshots

        # Undoing the only save so far removes the note it created; reads go back to
        # the declared defaults.
        undone = mcp(server, "undo", {"commit": snapshots[0][0][:8]})
        assert not undone.is_error, undone.content[0].text
        assert not (server.vault / NOTE).exists()
        assert http.get("/v1/plugins/settingsprobe/settings").json()["settings"]["interval"] == 10

        # The next save recreates the note with the submitted values.
        saved2 = http.put("/v1/plugins/settingsprobe/settings", json={"interval": 5, "flag": True})
        assert saved2.status_code == 200 and saved2.json()["settings"]["flag"] is True

        # Hand edits stay authoritative: the undeclared key survives the next save.
        (server.vault / NOTE).write_text(
            note_text(server).replace("---\n", "---\nlabel: hand\ncustom: keep\n", 1),
            encoding="utf-8", newline="\n")
        state = http.get("/v1/plugins/settingsprobe/settings").json()
        assert state["settings"] == {"label": "hand", "interval": 5, "flag": True}

        saved3 = http.put("/v1/plugins/settingsprobe/settings", json={"interval": 7})
        assert saved3.status_code == 200 and saved3.json()["settings"]["interval"] == 7
        after = note_text(server)
        assert "label: hand" in after and "custom: keep" in after and "interval: 7" in after
        snapshots = commits(server, "plugin:settingsprobe")
        assert len(snapshots) == 3 and touched_files(server, snapshots[0][0]) == [NOTE]

    # The values survive a service restart, hand edits included.
    server.restart()
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        state = http.get("/v1/plugins/settingsprobe/settings").json()
        assert state["settings"] == {"label": "hand", "interval": 7, "flag": True}

        # Undoing the last save restores the hand-edited values; the note and its
        # undeclared key stay.
        undone = mcp(server, "undo", {"commit": snapshots[0][0][:8]})
        assert not undone.is_error, undone.content[0].text
        assert "custom: keep" in note_text(server) and "interval: 5" in note_text(server)
        state = http.get("/v1/plugins/settingsprobe/settings").json()
        assert state["settings"] == {"label": "hand", "interval": 5, "flag": True}
        assert state["note"] == NOTE

    assert save_manifest({
        "declarations": [d["key"] for d in initial.json()["declarations"]],
        "tasks_settings_status": 404,
        "unauthenticated_status": 401,
        "saved_settings": {"label": "hello", "interval": 5, "flag": False},
        "note_path": NOTE,
        "note_is_frontmatter_only": text.startswith("---\n") and text.endswith("---\n"),
        "snapshot_counts": [1, 3],
        "snapshot_files": [touched_files(server, snapshots[0][0]), touched_files(server, snapshots[-1][0])],
        "history_source_rows": True,
        "noop_writes_nothing": True,
        "undo_of_first_save_removes_note": True,
        "hand_edit_read_back": {"label": "hand", "interval": 5, "flag": True},
        "after_restart": {"label": "hand", "interval": 7, "flag": True},
        "after_undo_last_save": {"settings": state["settings"], "note": state["note"]},
    }) == {
        "declarations": ["label", "interval", "flag"],
        "tasks_settings_status": 404,
        "unauthenticated_status": 401,
        "saved_settings": {"label": "hello", "interval": 5, "flag": False},
        "note_path": "Ark 工作区/settingsprobe/settings.md",
        "note_is_frontmatter_only": True,
        "snapshot_counts": [1, 3],
        "snapshot_files": [[NOTE], [NOTE]],
        "history_source_rows": True,
        "noop_writes_nothing": True,
        "undo_of_first_save_removes_note": True,
        "hand_edit_read_back": {"label": "hand", "interval": 5, "flag": True},
        "after_restart": {"label": "hand", "interval": 7, "flag": True},
        "after_undo_last_save": {"settings": {"label": "hand", "interval": 5, "flag": True},
                                 "note": "Ark 工作区/settingsprobe/settings.md"},
    }


def test_settings_refusals_never_write(start_serve, save_manifest, tmp_path, monkeypatch):
    plugin_home(tmp_path, monkeypatch, {"settingsprobe": SETTINGSPROBE_BACKEND})
    server = start_serve(toml='\n[plugins]\nenabled = ["settingsprobe"]\n')
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        bad_bodies = [
            ("string interval", {"interval": "soon"}),
            ("number flag", {"flag": 1}),
            ("boolean interval", {"interval": True}),
            ("unknown key", {"nope": 1}),
            ("mixed valid and unknown", {"interval": 5, "nope": 1}),
            ("string flag", {"flag": "yes"}),
        ]
        refusals = {}
        for name, body in bad_bodies:
            response = http.put("/v1/plugins/settingsprobe/settings", json=body)
            assert response.status_code == 400, (name, response.status_code, response.text)
            refusals[name] = response.json()["error"]
        raw = http.put("/v1/plugins/settingsprobe/settings", content=b"{not json",
                       headers={"Content-Type": "application/json"})
        assert raw.status_code == 400
        non_object = http.put("/v1/plugins/settingsprobe/settings", json=[1, 2])
        assert non_object.status_code == 400
        # Nothing was written: no settings note, no snapshots.
        assert not (server.vault / NOTE).exists()
        assert commits(server) == []

    assert save_manifest({
        "refusal_errors_present": all(refusals.values()) and bool(raw.json()["error"]),
        "note_absent": not (server.vault / NOTE).exists(),
        "no_snapshots": commits(server) == [],
    }) == {"refusal_errors_present": True, "note_absent": True, "no_snapshots": True}


def test_settings_revoked_on_failure_disable_and_kept(start_serve, save_manifest, tmp_path, monkeypatch):
    plugin_home(tmp_path, monkeypatch, {
        "settingsprobe": SETTINGSPROBE_BACKEND,
        "latefail": LATE_FAIL_BACKEND,
        "baddecl": BAD_DECL_BACKEND,
    })
    server = start_serve(toml='\n[plugins]\nenabled = ["settingsprobe", "latefail", "baddecl"]\n')
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        catalog = {p["name"]: p for p in http.get("/v1/plugins").json()["plugins"]}
        assert catalog["settingsprobe"]["state"] == "enabled" and catalog["settingsprobe"]["settings"] is True
        assert catalog["latefail"]["state"] == "error" and catalog["latefail"]["settings"] is False
        assert catalog["baddecl"]["state"] == "error" and catalog["baddecl"]["settings"] is False
        for name in ("latefail", "baddecl"):
            assert http.get(f"/v1/plugins/{name}/settings").status_code == 404
        assert http.put("/v1/plugins/settingsprobe/settings", json={"label": "kept"}).status_code == 200
        kept = note_text(server)
        assert "label: kept" in kept
        config = server.vault / "ark.toml"
        config.write_text(
            config.read_text(encoding="utf-8").replace(
                '["settingsprobe", "latefail", "baddecl"]', '[]'), encoding="utf-8")
    server.restart()
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        disabled_status = http.get("/v1/plugins/settingsprobe/settings").status_code
        assert disabled_status == 404
        assert note_text(server) == kept
        base_sessions = http.get("/v1/sessions").status_code
        assert base_sessions == 200
        states = {p["name"]: p["state"] for p in http.get("/v1/plugins").json()["plugins"]}
        assert states["settingsprobe"] == "disabled"

    assert save_manifest({
        "states": {name: catalog[name]["state"] for name in ("settingsprobe", "latefail", "baddecl")},
        "settings_flag": {name: catalog[name]["settings"] for name in ("settingsprobe", "latefail", "baddecl")},
        "latefail_error": catalog["latefail"]["error"],
        "baddecl_error": catalog["baddecl"]["error"],
        "failed_settings_status": 404,
        "healthy_note": "label: kept" in kept,
        "disabled_settings_status": disabled_status,
        "data_kept_after_disable": note_text(server) == kept,
        "base_sessions_status": base_sessions,
        "plugin_state_after_disable": states["settingsprobe"],
    }) == {
        "states": {"settingsprobe": "enabled", "latefail": "error", "baddecl": "error"},
        "settings_flag": {"settingsprobe": True, "latefail": False, "baddecl": False},
        "latefail_error": "failed after declaring settings",
        "baddecl_error": "setting 'bad' type must be one of string, number, boolean",
        "failed_settings_status": 404,
        "healthy_note": True,
        "disabled_settings_status": 404,
        "data_kept_after_disable": True,
        "base_sessions_status": 200,
        "plugin_state_after_disable": "disabled",
    }
