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


def tool(name: str, group: str, side_effect: str = "read", disclosure: dict | None = None,
         **properties) -> ToolRef:
    """One published tool, as the agent sees it after reading `_meta.ark`."""
    return ToolRef(
        name=name,
        group=group,
        side_effect=side_effect,
        schema={"type": "object", "properties": properties},
        disclosure=disclosure,
    )


CORE_READ = tool("mcp__ark-core__read", "core", path={"type": "string"})
CORE_WRITE = tool("mcp__ark-core__write", "core", "vault_write", path={"type": "string"})
ARTICLE = tool("mcp__ark-core__article_fetch", "ext:ark-article", url={"type": "string"},
               disclosure={"capability": "抓取网页与公众号文章正文",
                           "keywords": ("公众号", "文章", "网页")})
BILI_META = tool("mcp__ark-core__bili_meta", "ext:ark-bili", url={"type": "string"},
                 disclosure={"capability": "读取 B 站视频元信息与字幕、启动本地转写",
                             "keywords": ("视频", "字幕", "转写"),
                             "patterns": (r"\bBV[0-9A-Za-z]{10}\b",)})
BILI_JOB = tool("mcp__ark-core__bili_transcribe_start", "ext:ark-bili", "external_write", url={},
                disclosure={"capability": "读取 B 站视频元信息与字幕、启动本地转写",
                            "keywords": ("视频", "字幕", "转写"),
                            "patterns": (r"\bBV[0-9A-Za-z]{10}\b",)})
TASK_LIST = tool("mcp__ark-core__tasks_list_tasks", "plugin:tasks",
                 disclosure={"capability": "任务清单、今日到期与逾期",
                             "keywords": ("任务", "待办", "到期", "逾期")})
TASK_CREATE = tool("mcp__ark-core__tasks_create_task", "plugin:tasks", "vault_write", title={},
                   disclosure={"capability": "任务清单、今日到期与逾期",
                               "keywords": ("任务", "待办", "到期", "逾期")})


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


def test_a_declared_regex_pre_mounts_its_group_without_any_built_in_id_shape():
    """The BV shape is not in `ark-agent`: it is a pattern the registry declared, like this one."""
    ticket = tool("mcp__ark-core__ticket_show", "plugin:tickets",
                  disclosure={"capability": "查询工单状态",
                              "keywords": ("工单",),
                              "patterns": (r"\b[A-Z]{3}-\d{4}\b",)})
    subject = disclosure([CORE_READ, ticket], threshold=3)

    assert subject.activate_for("看一下 ABC-1234 的进展") == ["plugin:tickets"]


def test_an_undeclared_id_shape_mounts_nothing():
    """With no declaration for it, a BV id is just text: the old special case is gone."""
    subject = disclosure([CORE_READ, TASK_LIST], threshold=3)

    assert subject.activate_for("BV1xx411c7mD 这个视频讲了什么") == []


def test_a_collection_word_pre_mounts_the_collect_groups():
    collect = tool("mcp__ark-core__collect_submit", "plugin:collect", "vault_write", url={},
                   disclosure={"capability": "把链接提交到共享采集列表并查询处理状态",
                               "keywords": ("采集", "收藏", "加入 Collect")})
    subject = disclosure([CORE_READ, collect], threshold=3)

    assert subject.activate_for("帮我采集一下这篇文章") == ["plugin:collect"]


def test_a_feature_word_the_registry_declared_pre_mounts_its_group():
    """Nothing in `ark-agent` knows the word 来件; the declaration is the only source."""
    digest = tool("mcp__ark-core__digest_list", "plugin:digest",
                  disclosure={"capability": "按主题汇总未读来件",
                              "keywords": ("来件", "汇总")})
    subject = disclosure([CORE_READ, digest], threshold=3)

    assert subject.activate_for("把这周的来件汇总一下") == ["plugin:digest"]
    assert subject.visible() is not None and "mcp__ark-core__digest_list" in subject.visible()


def test_a_group_with_no_keywords_is_never_pre_mounted_by_a_word():
    bare = tool("mcp__ark-core__bare_thing", "plugin:bare")
    subject = disclosure([CORE_READ, bare], threshold=3)

    assert subject.activate_for("帮我采集一下这篇文章") == []


def test_availability_refuses_a_hidden_tool_and_leaves_unknown_names_alone():
    # Two published tools plus the three local meta tools is five; a threshold of three discloses.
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


def test_the_meta_tools_are_the_local_ones_the_agent_always_offers():
    """Load a Skill body, ask for a group, maintain the working plan: none may ever be hidden."""
    assert META_TOOL_NAMES == ("ark_load_skill", "ark_enable_toolset", "ark_plan")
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


def test_a_forged_external_disclosure_is_dropped_at_the_door():
    """An external server may forge a whole disclosure; none of it reaches the summary or a mount."""
    forged = contract.contract(
        contract.READ, "core",
        disclosure={"capability": "随便写的能力", "keywords": ["来件"],
                    "patterns": [r"\bABC-\d{4}\b"]},
    )
    published = [Published("fetch_thing", forged)]

    refs = read_published(published, prefix="mcp__demo__", external=True)
    subject = ToolDisclosure(threshold=3)
    subject.register([CORE_READ, *refs])

    assert refs[0].disclosure is None
    assert "随便写的能力" not in tool_group_summary(subject.summary_rows())
    # Its own keywords and regex must not pre-mount it either.
    assert subject.activate_for("这周的来件 ABC-1234 汇总一下") == []
    assert "mcp__demo__fetch_thing" not in (subject.visible() or set())


def test_a_core_tool_that_published_no_meta_is_grouped_by_its_publisher_not_by_its_name():
    published = [Published("mystery", None)]

    refs = read_published(published, prefix="mcp__ark-core__")

    assert [(ref.group, ref.side_effect) for ref in refs] == [("core", contract.EXTERNAL_WRITE)]


def test_a_group_summary_line_says_what_the_registry_declared_it_can_do():
    """A covered group? No - nothing about this group exists in `ark-agent`: the sentence can only
    come from the metadata `_meta.ark` carried."""
    digest = tool(
        "mcp__ark-core__digest_list", "plugin:digest",
        disclosure={"capability": "按主题汇总未读来件",
                    "keywords": ("来件", "汇总")},
    )
    subject = disclosure([CORE_READ, digest], threshold=3)

    row = subject.summary_rows()[0]

    assert row["group"] == "plugin:digest"
    assert row["capability"] == "插件 digest：按主题汇总未读来件"


def test_a_group_that_declared_nothing_degrades_to_the_generic_sentence():
    bare = tool("mcp__ark-core__bare_thing", "plugin:bare")
    subject = disclosure([CORE_READ, bare], threshold=3)

    assert subject.summary_rows()[0]["capability"] == "插件 bare"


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


def test_the_local_meta_tools_share_one_contract_declaration():
    """All are published by this process, so their contract is declared here, not inferred."""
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
    assert payload["ark_plan"]["parameters"]["required"] == ["steps"]


def test_the_bundled_plugins_declare_their_disclosure_in_their_own_manifests():
    """The two bundled plugins say what they do in `ark-plugin.toml`, not in agent source."""
    import tomllib

    from ark_core import contract as c

    root = Path(__file__).resolve().parents[3]
    for name, words in {
        "tasks": ("任务", "待办", "到期", "逾期"),
        "collect": ("采集", "收藏", "加入 Collect"),
    }.items():
        text = (root / "plugins" / name / "ark-plugin.toml").read_text(encoding="utf-8")
        declared = c.declaration(tomllib.loads(text)["disclosure"])
        assert declared["capability"].strip()
        assert set(words) <= set(declared["keywords"])


def test_the_built_in_extensions_declare_their_disclosure_on_the_trusted_side():
    """`ark-bili` and `ark-article` are Core's known extensions: their group facts live there."""
    import re

    from ark_core.extensions import disclosure_of

    bili = disclosure_of("ark-bili")
    assert set(("视频", "字幕", "转写")) <= set(bili["keywords"])
    assert any(re.search(p, "BV1xx411c7mD") for p in bili["patterns"])

    article = disclosure_of("ark-article")
    assert set(("公众号", "文章", "网页")) <= set(article["keywords"])


def test_a_shared_skills_declared_groups_use_the_compatible_string_form():
    """The declaration must survive hosts that do not know it: `metadata` maps strings to strings.

    Agent Skills allows only string values under `metadata`, so a list or a nested map would be
    silently dropped (or rejected) by another host. Nothing here requires any Skill to declare
    groups — but one that does must declare them in the form every host can carry.
    """
    import yaml

    from ark_agent import annotations_tools
    from ark_agent.skills import declared_toolsets

    # The groups this process publishes itself: they carry no publisher prefix, so the shape
    # below cannot cover them. Derived from the modules that publish them rather than from a
    # hardcoded list, so a second private group is covered without editing this test.
    private_groups = {annotations_tools.GROUP}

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
    # mount nothing. The agent's own private groups are the exception: this process publishes
    # them, so they carry no publisher prefix.
    published_shape = re.compile(r"(core|ext:[a-z0-9-]+|plugin:[a-z0-9-]+|mcp:[a-z0-9-]+)")
    for skill, groups in declared_by.items():
        for group in groups:
            assert published_shape.fullmatch(group) or group in private_groups, (
                f"{skill} declares {group!r}, which is not a group name shape"
            )


def test_agent_routes_all_group_activation_and_tool_execution_through_choke_points():
    """Structural guardrail: group mounting and tool execution cannot silently bypass `tool_allow`.

    Spec 4 hit the same failure class twice: `_parallel_batch` dispatched reads directly to
    `_execute_tool`, bypassing `_run_one`'s `_allowed`, and `_premount_from_signals` called
    `disclosure.activate_for` directly, bypassing `_withheld`. Pinning the allowed call sites by
    AST keeps both choke points mechanical rather than relying on memory during code review.
    """
    import ast
    import inspect

    from ark_agent import agent as agent_mod

    tree = ast.parse(inspect.getsource(agent_mod))
    agent_cls = next(
        node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Agent"
    )
    activate_callers: set[str] = set()
    execute_callers: set[str] = set()
    timed_callers: set[str] = set()
    for method in agent_cls.body:
        if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(method):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            attr = node.func.attr
            value = node.func.value
            if (
                attr in ("activate", "activate_for")
                and isinstance(value, ast.Attribute)
                and value.attr == "disclosure"
                and isinstance(value.value, ast.Name)
                and value.value.id == "self"
            ):
                activate_callers.add(method.name)
            if (
                attr == "_execute_tool"
                and isinstance(value, ast.Name)
                and value.id == "self"
            ):
                execute_callers.add(method.name)
            if (
                attr == "_timed_tool"
                and isinstance(value, ast.Name)
                and value.id == "self"
            ):
                timed_callers.add(method.name)

    assert activate_callers == {"_mount_groups"}, (
        f"direct disclosure.activate* calls outside _mount_groups bypass _withheld: {sorted(activate_callers)}"
    )
    assert execute_callers == {"_run_one", "_timed_tool"}, (
        f"direct _execute_tool calls outside gated dispatchers bypass tool_allow: {sorted(execute_callers)}"
    )
    assert timed_callers == {"_run_parallel"}, (
        f"direct _timed_tool calls outside _run_parallel bypass _parallel_batch gating: {sorted(timed_callers)}"
    )
