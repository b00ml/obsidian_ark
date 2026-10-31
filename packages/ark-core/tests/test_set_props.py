"""`set_props`, observed through the tool result, vault files and `git log`."""

from test_patch import assert_refused_without_trace, read, subjects

WITH_PROPS = (
    "---\n"
    "title: 方舟计划\n"
    "# 手写注释\n"
    "tags:\n"
    "  - 旧标签\n"
    "  - 另一个\n"
    "status: draft\n"
    "---\n"
    "# 方舟计划\n\n正文：目标。\n"
)


def note(ark_server, path="笔记/属性.md", text=WITH_PROPS):
    ark_server.text("write", path=path, content=text, mode="create")


def refused(ark_server, **call):
    return assert_refused_without_trace(ark_server, tool="set_props", **call)


def test_set_props_changes_one_field_and_keeps_the_rest_and_the_body(ark_server):
    note(ark_server)
    before = len(subjects(ark_server.vault))

    ark_server.text("set_props", path="笔记/属性.md", props={"status": "done"})

    assert read(ark_server.vault, "笔记/属性.md") == WITH_PROPS.replace("status: draft", "status: done")
    assert subjects(ark_server.vault)[0] == "ark(unknown): set_props 笔记/属性.md"
    assert len(subjects(ark_server.vault)) == before + 1


def test_set_props_replaces_a_list_value_whole_and_leaves_neighbours_alone(ark_server):
    note(ark_server)

    ark_server.text("set_props", path="笔记/属性.md", props={"tags": ["项目", "进行中"]})

    assert read(ark_server.vault, "笔记/属性.md") == WITH_PROPS.replace(
        "tags:\n  - 旧标签\n  - 另一个\n", 'tags: ["项目", "进行中"]\n'
    )


def test_set_props_adds_a_new_field_at_the_end_of_the_frontmatter(ark_server):
    note(ark_server)

    ark_server.text("set_props", path="笔记/属性.md", props={"priority": 2, "done": False})

    assert read(ark_server.vault, "笔记/属性.md") == WITH_PROPS.replace(
        "status: draft\n---\n", "status: draft\npriority: 2\ndone: false\n---\n"
    )


def test_set_props_creates_frontmatter_for_a_note_without_any(ark_server):
    ark_server.text("set_props", path="收件箱.md", props={"tags": ["待办"]})

    assert read(ark_server.vault, "收件箱.md") == '---\ntags: ["待办"]\n---\n# 收件箱\n\n待整理。\n'


def test_string_values_that_yaml_would_misread_are_quoted(ark_server):
    note(ark_server)

    ark_server.text("set_props", path="笔记/属性.md", props={"status": "true", "title": "含: 冒号"})

    text = read(ark_server.vault, "笔记/属性.md")
    assert 'status: "true"\n' in text
    assert 'title: "含: 冒号"\n' in text


def test_set_props_to_the_current_value_is_refused_without_trace(ark_server):
    note(ark_server)

    refused(ark_server, path="笔记/属性.md", props={"status": "draft"})


def test_set_props_on_a_missing_note_is_refused_without_trace(ark_server):
    refused(ark_server, path="笔记/没有.md", props={"a": 1})


def test_set_props_with_no_props_or_a_bad_key_is_refused_without_trace(ark_server):
    refused(ark_server, path="收件箱.md", props={})
    refused(ark_server, path="收件箱.md", props={"a: b": 1})
    refused(ark_server, path="收件箱.md", props={"": 1})


def test_set_props_in_raw_is_refused_without_trace(ark_server):
    refused(ark_server, path="raw/原文.md", props={"a": 1})


def test_set_props_outside_the_vault_is_refused_without_trace(ark_server):
    refused(ark_server, path="../外面.md", props={"a": 1})
    refused(ark_server, path=str(ark_server.vault / "收件箱.md"), props={"a": 1})


def test_host_is_recorded_for_set_props(ark_server):
    ark_server.text("set_props", path="收件箱.md", props={"a": 1}, host="claude-code")

    assert subjects(ark_server.vault)[0] == "ark(claude-code): set_props 收件箱.md"
