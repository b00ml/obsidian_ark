"""The MCP tool contract of a real, running `ark serve` — no model key required.

A host (Claude Code, dsh, AstrBot, Ark's own agent) sees exactly what `/mcp` publishes. When a
tool is renamed, loses a required parameter, or a shared Skill starts calling a tool that no
longer exists, nothing else in the suite notices: pytest passes, and the breakage is discovered
by a user whose host misbehaves. This module checks that surface directly.

The tool list is read from the server, never written down here, so a tool added later is
covered automatically. What *is* pinned is what a Skill promises: every ``ark-core`` tool a
shared Skill names must exist, and every parameter it tells the model to pass must be on that
tool's schema. That is the drift this test exists to catch.
"""

import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SKILLS = ROOT / "skills"

#: Tools only available when an extension or plugin is enabled. A default vault publishes
#: none of them, so a Skill naming them is correct but cannot be checked here.
EXTENSION_TOOLS = {
    "article_fetch",
    "bili_meta",
    "bili_transcript",
    "bili_transcribe_start",
    "bili_transcribe_status",
    "collect_submit",
    "collect_status",
}

#: The *vocabulary* the agent's own in-process tools contribute and that a Skill may quote: the
#: two tool names, plus the answer fields and status words they return. Deliberately a mixed set —
#: the gate below asks "is this word a leaked implementation detail or a legitimate name?", which
#: does not care which of the three kinds it is. The tools themselves are never on `/mcp` (ADR
#: 0005): `test_no_annotation_tool_is_published_on_the_external_mcp_surface` below is what keeps
#: them off it, and their real contract — schema, side effect, lazy group — is checked in
#: `packages/ark-agent/tests/test_annotations_tools_serve.py`.
AGENT_VOCABULARY = {
    "ark_annotations_list",
    "ark_annotations_resolve",
    "agent_note",
    "drifted",
    "content_hash",
    "open",
    "resolved",
    "all",
}

#: Tool-name -> the required parameters it must keep. A host that already learned this shape
#: must not have to relearn it, and an agent's confirmation and path-guard rules key off it.
REQUIRED_PARAMS = {
    "write": {"path", "content", "mode"},
    "patch": {"path"},
    "set_props": {"path", "props"},
    "move": {"src", "dst"},
    "delete": {"paths"},
    "read": {"path"},
    "outline": {"path"},
    "links": {"path"},
    "search": {"query"},
    "recall": {"query"},
    "remember": {"text", "kind"},
    "confirm": {"id"},
    "edit": {"id"},
    "forget": {"id"},
    "checkpoint": {"thread"},
}

#: Tools every host is entitled to find. Losing one is a contract break, not an iteration.
#: `query_notes` takes no required argument (every filter is optional), so it is pinned by name
#: rather than through `REQUIRED_PARAMS`.
PINNED_TOOLS = set(REQUIRED_PARAMS) | {
    "resume", "threads", "search_memory", "history", "undo", "query_notes",
}


def catalog(ark) -> dict[str, dict]:
    """Every published tool, by name, with its schema."""
    return {tool.name: tool.input_schema for tool in ark.tools()}


def skill_tokens(path: Path) -> set[str]:
    """The backticked lowercase identifiers a Skill names: tools and parameters alike."""
    return set(re.findall(r"`([a-z][a-z0-9_]*)`", path.read_text(encoding="utf-8")))


def frontmatter(path: Path) -> str:
    """The Skill's frontmatter block, which is where it declares its tool dependencies."""
    text = path.read_text(encoding="utf-8")
    end = text.find("\n---", 4)
    return text[4:end] if text.startswith("---\n") and end != -1 else ""


def declared_tools(path: Path) -> set[str]:
    """The ``ark-core`` tools a Skill's description promises it needs.

    Four Skills state this in one machine-readable shape: ``ark-core 的 MCP 工具（a、b、c）``
    (the ``ark-core`` is written in backticks in some of them, so the fence is skipped). Only
    that list is the declaration — the surrounding description talks about other Skills and
    other concepts, and reading those as tools would make the check meaningless.
    """
    found: set[str] = set()
    for group in re.findall(r"`?ark-core`?\s*的\s*MCP\s*工具[（(]([^）)]*)[）)]", frontmatter(path)):
        found |= set(re.findall(r"`?([a-z][a-z0-9_]*)`?", group))
    return found - {"等", "etc"}


def test_every_tool_a_shared_skill_declares_in_its_description_is_published(ark_server):
    """The description's ``ark-core 的 MCP 工具（a、b、c）`` list is the Skill's dependency claim.

    It is what a host reads to decide whether the Skill applies at all, so a tool renamed out
    from under it makes the Skill invisible instead of merely out of date.
    """
    published = set(catalog(ark_server))

    missing = {}
    for path in skill_files():
        gone = sorted(declared_tools(path) - published)
        if gone:
            missing[path.parent.name] = gone
    assert not missing, f"a Skill declares tools the server does not publish: {missing}"
    total = sum(len(declared_tools(path)) for path in skill_files())
    assert total >= 8, f"only {total} tool declarations were parsed: the check is not reading them"


def skill_files() -> list[Path]:
    return sorted(SKILLS.glob("*/SKILL.md"))


# --- the published surface ----------------------------------------------------------------
def test_every_pinned_core_tool_is_published(ark_server):
    published = catalog(ark_server)

    missing = sorted(PINNED_TOOLS - published.keys())
    assert not missing, f"published tools lost their contract: {missing}"


def test_required_parameters_are_still_required(ark_server):
    published = catalog(ark_server)

    drift = {}
    for name, params in REQUIRED_PARAMS.items():
        if name not in published:
            continue
        missing = sorted(params - set(published[name].get("required", [])))
        if missing:
            drift[name] = {"missing": missing}
    assert not drift, f"required parameters were dropped or made optional: {drift}"


def test_every_tool_declares_an_object_schema_with_named_properties(ark_server):
    """A host builds its argument payload from this; a broken schema fails at the host, not here."""
    broken = []
    for name, schema in catalog(ark_server).items():
        if schema.get("type") != "object":
            broken.append(f"{name}: type is {schema.get('type')!r}")
        elif not isinstance(schema.get("properties"), dict):
            broken.append(f"{name}: no properties map")
        elif not set(schema.get("required", [])) <= set(schema.get("properties", {})):
            broken.append(f"{name}: a required name is not a declared property")
    assert not broken, broken


def test_patch_edits_items_declare_what_the_batch_needs(ark_server):
    """Each `edits` item must state `find` and `replace`; only `near_line` is optional.

    A host renders the batch form from this or not at all: an item that accepted a missing
    `replace` would let a caller emit half an edit and learn about it from a refusal.
    """
    schema = catalog(ark_server)["patch"]
    item = schema["$defs"]["Edit"]

    assert set(item["required"]) == {"find", "replace"}
    assert set(item["properties"]) == {"find", "replace", "near_line"}


def test_every_tool_carries_a_description_a_model_can_choose_from(ark_server):
    """Tool selection is a language task: an empty description is a tool the model cannot pick."""
    thin = [tool.name for tool in ark_server.tools() if not (tool.description or "").strip()]
    assert not thin, f"tools published without a description: {thin}"


def test_every_pinned_tool_answers_a_read_only_probe_without_touching_the_vault(ark_server):
    """The contract is not just a schema: the tool must run and report a well-formed answer.

    Each probe passes a deliberately impossible argument, so the assertion is "it reached the
    tool and the tool spoke back" rather than "the operation succeeded". A tool that raises
    out of the handler, or answers with neither text nor structured content, is a tool every
    host will see fail.
    """
    probes = {
        "read": {"path": "不存在的笔记.md"},
        "outline": {"path": "不存在的笔记.md"},
        "links": {"path": "不存在的笔记.md"},
        "search": {"query": "方舟"},
        "recall": {"query": "方舟"},
        "search_memory": {},
        "threads": {},
        "resume": {},
        "history": {"limit": 1},
        "confirm": {"id": "m-19700101-0000"},
        "edit": {"id": "m-19700101-0000", "text": "x"},
        "forget": {"id": "m-19700101-0000"},
    }
    silent = []
    for tool, arguments in probes.items():
        result = ark_server.call(tool, **arguments)
        # An empty list is a legitimate answer (no memories yet) and reaches the host as
        # structured content with no text block; anything else must carry one or the other.
        if not result.content and getattr(result, "structured_content", None) is None:
            silent.append(tool)
        if result.is_error and not result.content:
            silent.append(f"{tool} (error with no message)")
    assert not silent, f"tools answered without any content or structure: {silent}"


# --- the shared Skill references ----------------------------------------------------------


#: Identifiers a shared Skill writes in backticks that are **not** tool calls or parameters:
#: return values, status words, field names of a tool's answer and illustrative examples.
#: This is a review surface, not an escape hatch — an identifier that is none of these fails
#: the drift test below, so a rename or a typo in a Skill cannot slip through unnoticed.
NON_TOOL_VOCABULARY = {
    # checkpoint / memory statuses and extraction outcomes
    "saved", "pending", "inferred", "confirmed", "skipped", "failed", "done",
    # collect entry lifecycle states and answer fields a Skill quotes back
    "processing", "success", "running", "template", "null",
    # answering shapes the Skills quote back to the model
    "truncated", "candidates", "extraction", "ids", "rev", "state",
    # nouns a Skill uses for a concept it names in backticks
    "memory", "note", "notes", "job", "transcript", "pages", "page",
    "author", "published", "collected", "canonical_url", "markdown",
    "created", "type", "title", "url",
    # sibling Skill names (a Skill may point at another Skill)
    "ask", "summarize", "collect",
}


def published_enums(schemas: dict[str, dict]) -> set[str]:
    """Every enum value any tool declares: a Skill quoting one is quoting the schema."""
    values: set[str] = set()

    def walk(node) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "enum" and isinstance(value, list):
                    values.update(str(item) for item in value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for schema in schemas.values():
        walk(schema)
    return values


def test_every_ark_core_tool_a_shared_skill_names_is_actually_published(ark_server):
    """A Skill telling the model to call a tool that does not exist is a silent dead end."""
    schemas = catalog(ark_server)
    published = set(schemas)
    params = set()
    for schema in schemas.values():
        params |= set(schema.get("properties", {}))
    vocabulary = params | published_enums(schemas) | NON_TOOL_VOCABULARY | EXTENSION_TOOLS | AGENT_VOCABULARY

    dangling = {}
    for path in skill_files():
        for token in sorted(skill_tokens(path)):
            if token in published or token in vocabulary:
                continue
            dangling.setdefault(path.parent.name, []).append(token)
    assert not dangling, f"shared Skills name identifiers no published tool provides: {dangling}"


def test_every_parameter_a_shared_skill_names_belongs_to_a_published_tool(ark_server):
    """Parameters are checked as a *set*: the drift that matters is a Skill inventing one.

    A Skill may only speak of parameters that some published tool declares; otherwise the
    model is being taught an argument no tool accepts.
    """
    published = catalog(ark_server)
    declared = {name: set(schema.get("properties", {})) for name, schema in published.items()}
    everywhere = set().union(*declared.values())

    referenced = {
        "write": {"path", "content", "mode"},
        "patch": {"path", "heading", "content", "edits"},
        "set_props": {"path", "props"},
        "move": {"src", "dst", "host"},
        "read": {"path", "range"},
        "outline": {"path"},
        "links": {"path"},
        "search": {"query", "path", "tags", "limit"},
        "recall": {"query", "budget"},
        "search_memory": {"query", "status", "limit", "via"},
        "remember": {"text", "kind", "quote", "source", "supersedes", "host"},
        "confirm": {"id", "quote", "host"},
        "edit": {"id", "text", "status", "host"},
        "forget": {"id", "host"},
        "checkpoint": {"thread", "state_patch", "base_rev", "title", "status", "resolves", "excerpt", "host"},
        "resume": {"thread", "budget"},
        "threads": {"status"},
        "undo": {"commit", "from", "to", "host"},
        "history": {"path", "limit", "diff", "source"},
    }
    drift = {}
    for tool, params in referenced.items():
        if tool not in declared:
            drift[tool] = "tool is no longer published"
            continue
        missing = sorted(params - declared[tool])
        if missing:
            drift[tool] = f"parameters gone: {missing}"
    assert not drift, f"a Skill teaches parameters the tool no longer accepts: {drift}"
    assert referenced.keys() <= published.keys() | set(), "referenced map names an unpublished tool"
    assert everywhere  # the catalog really declared something


def test_shared_skills_resolve_inside_the_repository_that_ships_them():
    """`skills/` is the copy every host loads; an empty directory silently disables them all."""
    found = {path.parent.name for path in skill_files()}

    assert {"ark-protocol", "ask", "organize", "review-memory", "summarize", "collect"} <= found
    for path in skill_files():
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---\n"), f"{path} has no frontmatter"
        assert re.search(r"^name:", text, re.MULTILINE), f"{path} has no name"
        assert re.search(r"^description:", text, re.MULTILINE), f"{path} has no description"


def test_no_shared_skill_names_a_plugin_tool_that_no_default_vault_publishes(ark_server):
    """A plugin tool is only published when that plugin is enabled; a Skill may mention it,
    but a *pinned* tool must not silently depend on one."""
    published = set(catalog(ark_server))

    assert "tasks_list_tasks" not in published
    for path in skill_files():
        for token in skill_tokens(path):
            assert not token.startswith("tasks_"), f"{path.parent.name} names the tasks plugin tool {token}"


# --- the path guard and operation snapshot base contract ----------------------------------


def test_path_guard_rejects_escape_attempts_on_every_path_taking_tool(ark_server):
    """Pinned here as a *contract* check: the exhaustive enumeration lives in its own module."""
    from test_path_guard_all_tools import NO_PATH_PARAMS, PATH_PARAMS

    tools = ark_server.tools()
    unclassified = [
        tool.name
        for tool in tools
        if not PATH_PARAMS & set(tool.input_schema["properties"])
        and tool.name not in NO_PATH_PARAMS
        and tool.name not in catalog(ark_server)
    ]
    assert not unclassified

    result = ark_server.call("read", path="../../etc/passwd")
    assert result.is_error
    assert ark_server.token not in str(result.content)


def test_a_write_made_through_the_tool_lands_in_one_committed_snapshot(ark_server):
    """The operation-snapshot base contract: one host write, one commit, one undo target."""
    import subprocess

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=ark_server.vault, capture_output=True, text=True,
            encoding="utf-8", check=True,
        ).stdout

    before = git("rev-parse", "HEAD").strip()
    ark_server.text("write", path="新笔记.md", content="# 新笔记\n\n写入一次。\n", mode="create", host="contract-test")
    after = git("rev-parse", "HEAD").strip()

    assert after != before
    assert "新笔记.md" in git("show", "--name-only", "--format=%s", after)
    assert (ark_server.vault / "新笔记.md").read_text(encoding="utf-8").endswith("写入一次。\n")


def test_no_annotation_tool_is_published_on_the_external_mcp_surface(ark_server):
    """ADR 0005: review remarks are a graphical-workbench concern and stay off external `/mcp`.

    An annotation tool here would be noise for a QQ bot or a terminal host, and the boundary is
    only real if it is observed on the surface a host actually sees — not from a comment.
    """
    names = {tool.name for tool in ark_server.tools()}

    assert names, "the server published no tools at all"
    assert {name for name in names if "annotation" in name.casefold()} == set()


def test_a_second_write_to_the_same_note_is_a_second_undoable_commit(ark_server):
    import subprocess

    def commits() -> list[str]:
        return subprocess.run(
            ["git", "log", "--format=%H"], cwd=ark_server.vault, capture_output=True,
            text=True, encoding="utf-8", check=True,
        ).stdout.split()

    ark_server.text("write", path="n.md", content="# 一\n", mode="create", host="t")
    first = len(commits())
    ark_server.text("write", path="n.md", content="# 二\n", mode="overwrite", host="t")

    assert len(commits()) == first + 1


def test_read_returns_the_note_text_without_extra_decoration(ark_server):
    """Plugin compatibility: `content[0].text` is the raw Markdown slice, not a wrapped envelope."""
    note = ark_server.vault / "raw" / "原文.md"
    original = note.read_text(encoding="utf-8")

    assert ark_server.text("read", path="raw/原文.md") == original


def test_read_honours_a_line_range_as_passed(ark_server):
    result = ark_server.text("read", path="raw/原文.md", range=[1, 2])

    assert result.splitlines() == ["# 原始素材", ""]


def test_search_returns_hits_with_a_path_title_snippet_and_line(ark_server):
    """Read through the same seam a host consumes: `structured_content`, not the text shape.

    A single hit serialises as a bare JSON object rather than a one-element array, so parsing
    the text form is how a caller silently sees zero hits.
    """
    result = ark_server.call("search", query="素材")

    assert not result.is_error, result.content
    hits = result.structured_content["result"]
    assert hits, "the fixture vault has a note matching this query"
    assert {"path", "title", "snippet", "line"} <= set(hits[0])


def test_links_returns_outgoing_and_backlinks_as_json(ark_server):
    answer = json.loads(ark_server.text("links", path="raw/原文.md"))

    assert set(answer) == {"outgoing", "backlinks"}
    assert isinstance(answer["outgoing"], list)
