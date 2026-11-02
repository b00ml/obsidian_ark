"""The Claude Code plugin files and the shared Skills parse and say what the tickets require."""

import json
import re
import sys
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


def _extension_tools(tmp_path, module: str) -> dict[str, set[str]]:
    from ark_testkit import StdioExtension

    extension = StdioExtension([sys.executable, "-m", module], env={}, log=tmp_path / f"{module}.log")
    return {tool.name: set(tool.input_schema["properties"]) for tool in extension.tools()}


def test_summarize_skill_is_valid_and_does_not_depend_on_scripts():
    fields = _frontmatter(_skill("summarize"))
    assert fields["name"] == "summarize"
    assert fields["description"]
    assert not (ROOT / "skills" / "summarize" / "scripts").exists()
    assert "scripts/" not in _skill("summarize")


def test_summarize_skill_names_the_flow_the_ticket_requires():
    text = _skill("summarize")
    for term in (
        "`search`", "`write`", "`history`", "`undo`", "`host`",
        "`bili_meta`", "`bili_transcript`", "`bili_transcribe_start`", "`bili_transcribe_status`", "`article_fetch`",
        "已有笔记", "重新生成", "收件箱/采集/", "转写可能有同音错字",
        "`source`", "`type`", "`author`", "`published`", "`collected`", "`tags`", "video", "article",
        "一句话摘要", "要点", "值得追问的问题",
    ):
        assert term in text, term
    assert text.index("`bili_transcribe_start`") < text.index("`bili_transcribe_status`")


def test_summarize_skill_ends_the_reply_after_starting_a_transcription_instead_of_waiting():
    text = _skill("summarize")
    assert "结束本次回复" in text
    assert "不要" in text and "轮询" in text


def test_summarize_skill_only_names_tools_and_parameters_the_servers_publish(ark_server, tmp_path):
    published = {
        "ark-core": {tool.name: set(tool.input_schema["properties"]) for tool in ark_server.tools()},
        "ark-bili": _extension_tools(tmp_path, "ark_bili"),
        "ark-article": _extension_tools(tmp_path, "ark_article"),
    }
    text = _skill("summarize")
    expected = {
        "ark-core": {
            "read": {"path"},
            "patch": {"path", "content", "heading", "host"},
            "search": {"query"},
            "write": {"path", "content", "mode", "host"},
            "history": {"limit"},
            "undo": set(),
        },
        "ark-bili": {
            "bili_meta": {"url"},
            "bili_transcript": {"url"},
            "bili_transcribe_start": {"url"},
            "bili_transcribe_status": {"job"},
        },
        "ark-article": {"article_fetch": {"url"}},
    }
    for server, tools in expected.items():
        for tool, params in tools.items():
            assert tool in published[server], f"{server} does not publish {tool}"
            assert params <= published[server][tool], (tool, params)
            assert f"`{tool}`" in text, tool


def test_summarize_skill_supports_current_note_mode():
    text = _skill("summarize")
    for term in ("`read`", "`patch`", "## 总结", "当前笔记", "来源::"):
        assert term in text, term


def test_organize_skill_is_valid():
    text = _skill("organize")
    fields = _frontmatter(text)
    assert fields["name"] == "organize"
    assert fields["description"]
    for tool in ("read", "search", "links", "set_props", "move"):
        assert f"`{tool}`" in text
    assert "[[" in text
    assert "host" in text
    assert "只读" in text


def test_review_memory_skill_is_valid():
    text = _skill("review-memory")
    fields = _frontmatter(text)
    assert fields["name"] == "review-memory"
    assert fields["description"]
    for tool in ("search_memory", "confirm", "edit", "forget"):
        assert f"`{tool}`" in text
    assert "推断" in text
    assert "host" in text
    assert "一次展示一条" in text
