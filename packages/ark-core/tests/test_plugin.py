"""The Claude Code plugin files and the shared `ask` Skill parse and say what the ticket requires."""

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
    text = (ROOT / "skills" / "ask" / "SKILL.md").read_text(encoding="utf-8")
    fields = _frontmatter(text)
    assert fields["name"] == "ask"
    assert fields["description"]
    for tool in ("search", "read", "links"):
        assert f"`{tool}`" in text
    assert "路径" in text
    assert "host" in text
    assert "undo" in text
