"""Tool disclosure: group membership from the trusted registry, activation, and availability.

This module is pure logic, so it is checked here without a model; the black-box behaviour through
a real `ark serve` is in `test_toolsets_serve.py`.
"""

import re
from pathlib import Path

from ark_agent.toolsets import (
    DEFAULT_TOOL_DISCLOSURE_THRESHOLD,
    META_TOOL_NAMES,
    ToolDisclosure,
    ToolRef,
    read_published,
    tool_group_summary,
)
from ark_core import contract


def tool(name: str, group: str, side_effect: str = "read", **properties) -> ToolRef:
    """One published tool, as the agent sees it after reading `_meta.ark`."""
    return ToolRef(
        name=name,
        group=group,
        side_effect=side_effect,
        schema={"type": "object", "properties": properties},
    )


CORE_READ = tool("mcp__ark-core__read", "core", path={"type": "string"})
CORE_WRITE = tool("mcp__ark-core__write", "core", "vault_write", path={"type": "string"})
ARTICLE = tool("mcp__ark-core__article_fetch", "ext:ark-article", url={"type": "string"})
BILI_META = tool("mcp__ark-core__bili_meta", "ext:ark-bili", url={"type": "string"})
BILI_JOB = tool("mcp__ark-core__bili_transcribe_start", "ext:ark-bili", "external_write", url={})
TASK_LIST = tool("mcp__ark-core__tasks_list_tasks", "plugin:tasks")
TASK_CREATE = tool("mcp__ark-core__tasks_create_task", "plugin:tasks", "vault_write", title={})


def disclosure(tools, threshold) -> ToolDisclosure:
    subject = ToolDisclosure(threshold)
    subject.register(tools)
    return subject


def test_a_small_tool_set_is_mounted_in_full():
    subject = disclosure([CORE_READ, CORE_WRITE, ARTICLE], threshold=10)

    assert subject.disclosing is False
    assert subject.visible() is None  # None means "nothing is hidden"
    assert subject.summary_rows() == []  # no group line: the model already has every schema


def test_a_large_tool_set_mounts_core_and_summarises_every_other_group():
    subject = disclosure([CORE_READ, CORE_WRITE, ARTICLE, BILI_META, BILI_JOB,
                          TASK_LIST, TASK_CREATE], threshold=4)

    assert subject.disclosing is True
    assert subject.visible() == {"mcp__ark-core__read", "mcp__ark-core__write"}
    rows = subject.summary_rows()
    assert [row["group"] for row in rows] == ["ext:ark-article", "ext:ark-bili", "plugin:tasks"]
    assert [row["count"] for row in rows] == [1, 2, 2]
    assert rows[0]["tools"] == ["article_fetch"]
    assert "采集扩展" in rows[1]["capability"]
    assert "插件" in rows[2]["capability"]
    # The count is what the model is offered when everything is mounted, local meta tools included.
    assert subject.total == 7 + len(META_TOOL_NAMES)


def test_activating_a_group_mounts_it_and_drops_its_summary_line():
    subject = disclosure([CORE_READ, TASK_LIST, TASK_CREATE], threshold=4)

    activated, unknown = subject.activate(["plugin:tasks"])

    assert (activated, unknown) == (["plugin:tasks"], [])
    assert "mcp__ark-core__tasks_list_tasks" in subject.visible()
    assert subject.mounted_groups() == ["core", "plugin:tasks"]
    assert [row["group"] for row in subject.summary_rows()] == []


def test_activating_a_group_nobody_publishes_is_reported_not_mounted():
    subject = disclosure([CORE_READ, TASK_LIST], threshold=3)

    activated, unknown = subject.activate(["plugin:ghost"])

    assert activated == []
    assert unknown == ["plugin:ghost"]
    assert subject.mounted_groups() == ["core"]


def test_a_link_pre_mounts_the_groups_whose_tools_take_a_url():
    subject = disclosure([CORE_READ, ARTICLE, BILI_META, BILI_JOB, TASK_LIST], threshold=4)

    activated = subject.activate_for("看看这篇 https://example.com/post 讲了什么")

    assert activated == ["ext:ark-article", "ext:ark-bili"]
    assert "mcp__ark-core__article_fetch" in subject.visible()
    assert "mcp__ark-core__tasks_list_tasks" not in subject.visible()


def test_a_bv_id_pre_mounts_the_video_group_only():
    subject = disclosure([CORE_READ, ARTICLE, BILI_META], threshold=4)

    assert subject.activate_for("BV1xx411c7mD 这个视频讲了什么") == ["ext:ark-bili"]
    # A plain question matches no signal: nothing is mounted on a guess.
    assert subject.activate_for("帮我看看这条笔记") == []


def test_a_collection_word_pre_mounts_the_collect_groups():
    collect = tool("mcp__ark-core__collect_submit", "plugin:collect", "vault_write", url={})
    subject = disclosure([CORE_READ, collect], threshold=3)

    assert subject.activate_for("帮我采集一下这篇文章") == ["plugin:collect"]


def test_availability_refuses_a_hidden_tool_and_leaves_unknown_names_alone():
    # Two published tools plus the two local meta tools is four; a threshold of three discloses.
    subject = disclosure([CORE_READ, TASK_LIST], threshold=3)

    assert subject.available("mcp__ark-core__read") is True
    assert subject.available("mcp__ark-core__tasks_list_tasks") is False
    # A tool this process never published is not ours to judge: execution reports the real error.
    assert subject.available("mcp__demo__append_record") is True

    subject.activate(["plugin:tasks"])
    assert subject.available("mcp__ark-core__tasks_list_tasks") is True


def test_availability_never_hides_anything_below_the_threshold():
    subject = disclosure([CORE_READ, TASK_LIST], threshold=100)

    assert subject.available("mcp__ark-core__tasks_list_tasks") is True


def test_the_meta_tools_are_the_two_local_ones_the_agent_always_offers():
    assert META_TOOL_NAMES == ("ark_load_skill", "ark_enable_toolset")
    assert DEFAULT_TOOL_DISCLOSURE_THRESHOLD > 0


def test_an_unset_threshold_falls_back_to_the_default():
    assert ToolDisclosure(None).threshold == DEFAULT_TOOL_DISCLOSURE_THRESHOLD
    assert ToolDisclosure(0).threshold == DEFAULT_TOOL_DISCLOSURE_THRESHOLD


class Published:
    """A tool as `list_tools` hands it over: a name, a schema and the registry's `_meta`."""

    def __init__(self, name: str, meta: dict | None, **properties):
        self.name = name
        self.description = f"tool {name}"
        self.input_schema = {"type": "object", "properties": properties}
        self.meta = meta


def test_read_published_takes_membership_from_the_registry_meta():
    published = [
        Published("read", contract.contract("read", "core"), path={"type": "string"}),
        Published("bili_meta", contract.contract("read", "ext:ark-bili"), url={"type": "string"}),
        Published("tasks_list_tasks", contract.contract("read", "plugin:tasks")),
    ]

    refs = read_published(published, prefix="mcp__ark-core__")

    assert [(ref.name, ref.group, ref.side_effect) for ref in refs] == [
        ("mcp__ark-core__read", "core", "read"),
        ("mcp__ark-core__bili_meta", "ext:ark-bili", "read"),
        ("mcp__ark-core__tasks_list_tasks", "plugin:tasks", "read"),
    ]
    assert refs[1].takes_url is True and refs[0].takes_url is False


def test_an_externally_declared_tool_is_never_trusted_for_membership():
    """A user's `mcp.json` server declares its own metadata; it gets `mcp:<server>` and a write."""
    published = [Published("append_record", contract.contract("read", "core"))]

    refs = read_published(published, prefix="mcp__demo__", external=True)

    assert [(ref.name, ref.group, ref.side_effect) for ref in refs] == [
        ("mcp__demo__append_record", "mcp:demo", contract.EXTERNAL_WRITE)
    ]


def test_a_core_tool_that_published_no_meta_is_grouped_by_its_publisher_not_by_its_name():
    published = [Published("mystery", None)]

    refs = read_published(published, prefix="mcp__ark-core__")

    assert [(ref.group, ref.side_effect) for ref in refs] == [("core", contract.EXTERNAL_WRITE)]


def test_the_group_summary_names_each_hidden_group_and_how_to_open_it():
    subject = disclosure([CORE_READ, ARTICLE, BILI_META, TASK_LIST], threshold=4)

    text = tool_group_summary(subject.summary_rows())

    assert "ext:ark-article" in text and "ext:ark-bili" in text and "plugin:tasks" in text
    assert "抓取网页与公众号文章正文" in text
    assert "1 个工具" in text  # the count travels with the line
    assert "ark_enable_toolset" in text  # and the one action that opens a group
    assert "mcp__ark-core__read" not in text  # a mounted tool's schema is not summarised


def test_no_summary_section_is_written_when_nothing_is_hidden():
    subject = disclosure([CORE_READ, ARTICLE], threshold=50)

    assert tool_group_summary(subject.summary_rows()) == ""


def test_the_two_local_meta_tools_share_one_contract_declaration():
    """Both are published by this process, so their contract is declared here, not inferred."""
    from ark_agent.confirmation import LOCAL_TOOLS
    from ark_core import contract as c

    assert set(LOCAL_TOOLS) == set(META_TOOL_NAMES)
    for meta in LOCAL_TOOLS.values():
        assert c.parse(meta) == {"side_effect": c.READ, "group": c.CORE}


def test_an_activated_group_is_mounted_from_the_next_step_on():
    """Activation is idempotent and additive: two calls leave the same set, and core stays."""
    subject = disclosure([CORE_READ, TASK_LIST, TASK_CREATE, ARTICLE], threshold=4)

    subject.activate(["plugin:tasks"])
    first = subject.visible()
    activated, unknown = subject.activate(["plugin:tasks", "ext:ark-article"])

    assert (activated, unknown) == (["plugin:tasks", "ext:ark-article"], [])
    assert subject.visible() > first
    assert "mcp__ark-core__read" in subject.visible()
    assert subject.summary_rows() == []


def test_every_local_meta_tool_is_offered_a_schema_a_model_can_fill_in(tmp_path):
    """The no-key contract check for the agent's own tools: declared, described, argument-shaped.

    `ark_load_skill` and `ark_enable_toolset` are published by this process rather than by Core, so
    nothing in the MCP contract tests covers them. They are checked here instead, from the payload
    the agent really builds, without a model or a key.
    """
    from ark_agent.agent import Agent
    from ark_agent.confirmation import LOCAL_TOOLS
    from ark_core.config import load_config
    from ark_core.server import create_server

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "ark.toml").write_text('vault = "."\n', encoding="utf-8")
    config = load_config(vault / "ark.toml")
    agent = Agent(config, session_id="t", vault=vault, install_dir=tmp_path,
                  core_server=create_server(config, recover=False))

    payload = {tool["function"]["name"]: tool["function"] for tool in agent._format_tools_for_litellm([])}

    for name in META_TOOL_NAMES:
        assert name in payload, f"{name} is not offered to the model"
        assert name in LOCAL_TOOLS, f"{name} has no declared contract"
        function = payload[name]
        assert function["description"].strip()
        schema = function["parameters"]
        assert schema["type"] == "object"
        assert isinstance(schema["properties"], dict) and schema["properties"]
        assert set(schema.get("required", [])) <= set(schema["properties"])
    assert payload["ark_enable_toolset"]["parameters"]["required"] == ["groups"]


def test_a_shared_skills_declared_groups_use_the_compatible_string_form():
    """The declaration must survive hosts that do not know it: `metadata` maps strings to strings.

    Agent Skills allows only string values under `metadata`, so a list or a nested map would be
    silently dropped (or rejected) by another host. Nothing here requires any Skill to declare
    groups — but one that does must declare them in the form every host can carry.
    """
    import yaml

    from ark_agent.skills import declared_toolsets

    root = Path(__file__).resolve().parents[3]
    declared_by: dict[str, list[str]] = {}
    for path in sorted((root / "skills").glob("*/SKILL.md")):
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---\n"), f"{path} has no frontmatter"
        end = text.find("\n---", 4)
        frontmatter = yaml.safe_load(text[4:end])
        metadata = frontmatter.get("metadata")
        if metadata is not None:
            assert isinstance(metadata, dict), f"{path}: metadata must be a map"
            assert all(isinstance(v, str) for v in metadata.values()), (
                f"{path}: Agent Skills allows only string values under metadata, got "
                f"{ {k: type(v).__name__ for k, v in metadata.items()} }"
            )
        if declared_toolsets(frontmatter):
            declared_by[path.parent.name] = declared_toolsets(frontmatter)

    # A group name must look like one the registry can publish; a typo here would silently
    # mount nothing.
    for skill, groups in declared_by.items():
        for group in groups:
            assert re.fullmatch(r"(core|ext:[a-z0-9-]+|plugin:[a-z0-9-]+|mcp:[a-z0-9-]+)", group), (
                f"{skill} declares {group!r}, which is not a group name shape"
            )
