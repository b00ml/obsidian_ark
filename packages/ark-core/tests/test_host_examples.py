"""The Codex, dsh and AstrBot connection examples parse, point at the same Core, and carry no literal token."""

import json
import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
CORE_URL = "http://127.0.0.1:8650/mcp"


class _JsExpr(str):
    """A `!!js` scalar: dsh evaluates it at startup, so here it is only the source text."""


class _DshLoader(yaml.SafeLoader):
    pass


_DshLoader.add_constructor("tag:yaml.org,2002:js", lambda loader, node: _JsExpr(loader.construct_scalar(node)))


def _readme_section(heading: str) -> str:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.DOTALL | re.MULTILINE)
    assert match, f"README.md has no '## {heading}' section"
    return match.group(1)


def test_claude_code_and_example_hosts_use_the_same_core_url():
    claude = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["ark-core"]
    assert claude["url"] == CORE_URL


def test_codex_example_is_one_http_server_with_bearer_token_from_env():
    path = ROOT / "examples" / "codex" / "config.toml"
    text = path.read_text(encoding="utf-8")
    servers = tomllib.loads(text)["mcp_servers"]
    assert list(servers) == ["ark-core"]
    assert servers["ark-core"] == {"url": CORE_URL, "bearer_token_env_var": "ARK_TOKEN"}
    assert "Bearer" not in text  # the token is read from the environment, never written here


def _dsh_entries() -> list[dict]:
    path = ROOT / "examples" / "dsh" / "cordis.patch.yml"
    patch = yaml.load(path.read_text(encoding="utf-8"), Loader=_DshLoader)
    assert isinstance(patch, list) and len(patch) == 1
    entries = patch[0]["insert"]
    assert all(entry["name"] == "@deepseek-ai/dsh-mcp-client" for entry in entries)
    return entries


def test_dsh_example_connects_core_over_streamable_http_with_bearer_token_from_env():
    entries = {entry["config"]["serverName"]: entry["config"] for entry in _dsh_entries()}
    assert list(entries) == ["ark-core", "ark-bili", "ark-article"]
    for name in entries:
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name)
    config = entries["ark-core"]
    assert config["transport"] == "streamable-http"
    assert config["url"] == CORE_URL
    authorization = config["headers"]["Authorization"]
    assert isinstance(authorization, _JsExpr), "Authorization must be a !!js expression, not a literal token"
    assert "process.env.ARK_TOKEN" in authorization


def test_dsh_example_runs_the_two_extensions_over_stdio_with_an_env_file():
    entries = {entry["config"]["serverName"]: entry["config"] for entry in _dsh_entries()}
    for name in ("ark-bili", "ark-article"):
        config = entries[name]
        assert config["transport"] == "stdio"
        assert _extension_command(config["command"], config["args"], name)
        assert not set(config) & {"env", "headers"}, "credentials come from the vault .env, not from this file"


def _extension_command(command: str, args: list[str], name: str) -> bool:
    """`uv run --directory <repo> --package <name> <name> --env-file <vault>/.env`, as the spec shows."""
    assert command == "uv"
    assert args[:2] == ["run", "--directory"]
    assert args[args.index("--package") + 1] == name
    assert args[args.index("--package") + 2] == name
    assert args[-2] == "--env-file" and args[-1].endswith(".env")
    return True


def test_claude_code_plugin_runs_the_two_extensions_over_stdio_with_an_env_file():
    servers = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert list(servers) == ["ark-core", "ark-bili", "ark-article"]
    for name in ("ark-bili", "ark-article"):
        server = servers[name]
        assert server.get("type", "stdio") == "stdio"
        assert _extension_command(server["command"], server["args"], name)
        assert not set(server) & {"env", "headers", "url"}, "credentials come from the vault .env, not from this file"


def test_host_examples_carry_no_plaintext_token_or_bilibili_credentials():
    texts = {
        ".mcp.json": (ROOT / ".mcp.json").read_text(encoding="utf-8"),
        "dsh": (ROOT / "examples" / "dsh" / "cordis.patch.yml").read_text(encoding="utf-8"),
        "astrbot": (ROOT / "examples" / "astrbot" / "mcp_server.json").read_text(encoding="utf-8"),
    }
    for where, text in texts.items():
        assert not re.search(r"BILI_(SESSDATA|JCT|BUVID3)", text), f"{where} must not name B站 credentials"
        assert not re.search(r"Bearer (?!\$\{)[A-Za-z0-9_-]{8,}", text), f"{where} has a literal bearer token"


def test_readme_marks_codex_and_dsh_as_pending_acceptance():
    for heading in ("接入 Codex", "接入 dsh"):
        section = _readme_section(heading)
        assert "待验收" in section
        assert "手动验收" in section


def test_readme_manual_acceptance_lists_steps_and_release_prerequisite():
    section = _readme_section("Codex 与 dsh 的手动验收")
    for phrase in ("没找到", "撤销", "Comments", "首次公开发布"):
        assert phrase in section


ASTRBOT = ROOT / "examples" / "astrbot"
# AstrBot v4.29.4 stdio allowlist (spec, Further Notes); `ASTRBOT_MCP_STDIO_ALLOWED_COMMANDS` overrides it.
ASTRBOT_STDIO_COMMANDS = {
    "python", "python3", "py", "node", "npx", "npm", "pnpm", "yarn", "bun", "bunx", "deno", "uv", "uvx",
}
SKILL_ORDER = ("ark-protocol", "ask", "summarize")


def _astrbot_servers() -> dict[str, dict]:
    return json.loads((ASTRBOT / "mcp_server.json").read_text(encoding="utf-8"))["mcpServers"]


def _skill_body(name: str) -> str:
    text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    match = re.match(r"---\n.*?\n---\n(.*)\Z", text, re.DOTALL)
    assert match, f"skills/{name}/SKILL.md has no frontmatter"
    return match.group(1).strip()


def test_astrbot_persona_is_the_three_skill_bodies_concatenated_in_order():
    persona = (ASTRBOT / "persona.md").read_text(encoding="utf-8")
    assert persona == "\n\n".join(_skill_body(name) for name in SKILL_ORDER) + "\n"
    assert not persona.startswith("---"), "frontmatter must be stripped"
    assert "description:" not in persona.split("# ark-protocol", 1)[0]
    positions = [persona.index(f"# {name}：") for name in SKILL_ORDER]
    assert positions == sorted(positions)


def test_astrbot_persona_generator_reproduces_the_committed_persona():
    import importlib.util

    spec = importlib.util.spec_from_file_location("build_persona", ASTRBOT / "build_persona.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.build_persona() == (ASTRBOT / "persona.md").read_text(encoding="utf-8")


def test_astrbot_example_connects_core_over_streamable_http_with_a_bearer_placeholder():
    servers = _astrbot_servers()
    assert list(servers) == ["ark-core", "ark-bili", "ark-article"]
    core = servers["ark-core"]
    assert core["transport"] == "streamable_http"
    assert core["url"] == CORE_URL
    assert re.fullmatch(r"Bearer <[A-Z_]+>", core["headers"]["Authorization"])


def test_astrbot_example_runs_the_extensions_over_stdio_inside_the_default_allowlist():
    servers = _astrbot_servers()
    for name in ("ark-bili", "ark-article"):
        config = servers[name]
        assert config["command"] in ASTRBOT_STDIO_COMMANDS
        assert "-c" not in config["args"], "AstrBot rejects `python -c`"
        assert _extension_command(config["command"], config["args"], name)
        assert not set(config) & {"env", "headers", "url"}, "credentials come from the vault .env, not from this file"


def test_astrbot_example_documents_deployment_premises():
    text = (ASTRBOT / "README.md").read_text(encoding="utf-8")
    for phrase in ("同一台机器", "源码部署", "Computer Use", "build_persona.py", "待验收"):
        assert phrase in text, phrase


def test_readme_marks_astrbot_as_pending_acceptance_not_supported():
    section = _readme_section("接入 AstrBot")
    assert "待验收" in section
    assert "docs/acceptance-astrbot.md" in section
    assert "已支持" not in section, "AstrBot is marked supported only after the manual acceptance run"
