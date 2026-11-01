"""The Claude Code plugin files and the shared Skills parse and say what the tickets require."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, "SKILL.md must start with a --- frontmatter block"
    fields = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def _skill(name: str) -> str:
    return (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")


def test_plugin_manifest_has_only_the_required_name():
    manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert manifest == {"name": "ark"}


def test_plugin_mcp_config_connects_to_local_core_with_bearer_env_token():
    config = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))
    server = config["mcpServers"]["ark-core"]
    assert server["type"] == "http"
    assert server["url"] == "http://127.0.0.1:8650/mcp"
    assert server["headers"] == {"Authorization": "Bearer ${ARK_TOKEN}"}


def test_ask_skill_is_valid_and_read_only_by_default():
    text = _skill("ask")
    fields = _frontmatter(text)
    assert fields["name"] == "ask"
    assert fields["description"]
    for tool in ("search", "read", "links"):
        assert f"`{tool}`" in text
    assert "路径" in text
    assert "host" in text
    assert "undo" in text


def test_every_skill_directory_has_a_skill_named_after_it():
    names = sorted(p.name for p in (ROOT / "skills").iterdir() if p.is_dir())
    assert "ark-protocol" in names and "ask" in names
    for name in names:
        fields = _frontmatter(_skill(name))
        assert fields["name"] == name
        assert fields["description"]


def test_ark_protocol_skill_does_not_depend_on_scripts():
    assert not (ROOT / "skills" / "ark-protocol" / "scripts").exists()
    assert "scripts/" not in _skill("ark-protocol")


def test_ark_protocol_names_the_calls_and_rules_the_ticket_requires():
    text = _skill("ark-protocol")
    for term in (
        "`resume`", "`checkpoint`", "`remember`", "`confirm`", "`edit`", "`supersedes`",
        "`base_rev`", "`excerpt`", "`resolves`", "`saved`", "`pending`",
        "候选", "其他宿主可以接着", "推测，未确认", "host",
    ):
        assert term in text, term


def test_ask_skill_uses_recall_and_keeps_notes_and_memory_apart():
    text = _skill("ask")
    for term in ("`recall`", "笔记出处", "记忆条目", "推测，未确认"):
        assert term in text, term


def test_skills_only_name_tools_and_parameters_the_server_publishes(ark_server):
    published = {tool.name: set(tool.input_schema["properties"]) for tool in ark_server.tools()}
    protocol = _skill("ark-protocol")
    for tool in ("resume", "checkpoint", "threads", "remember", "confirm", "edit"):
        assert tool in published, tool
        assert f"`{tool}`" in protocol, tool
    assert {"base_rev", "resolves", "excerpt", "state_patch", "host"} <= published["checkpoint"]
    assert {"supersedes", "host"} <= published["remember"]
    assert {"quote", "host"} <= published["confirm"]
    assert "recall" in published
    every_param = set().union(*published.values())
    for name in ("host", "base_rev", "resolves", "excerpt", "supersedes", "state_patch"):
        assert name in every_param, name
