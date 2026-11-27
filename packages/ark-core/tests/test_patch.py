"""`patch`, observed through the tool result, vault files and `git log`."""

import re
import subprocess


def git(vault, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def subjects(vault) -> list[str]:
    """Commit subjects, newest first."""
    return git(vault, "log", "--format=%s").splitlines()


def read(vault, rel: str) -> str:
    return (vault / rel).read_text(encoding="utf-8")


def test_find_replace_changes_only_the_matched_text_and_commits(ark_server):
    before = len(subjects(ark_server.vault))

    ark_server.text("patch", path="笔记/方舟计划.md", find="第三行：风险", replace="第三行：风险与对策")

    assert read(ark_server.vault, "笔记/方舟计划.md") == (
        "# 方舟计划\n\n第一行：目标\n第二行：范围\n第三行：风险与对策\n第四行：里程碑\n"
    )
    assert subjects(ark_server.vault)[0] == "ark(unknown): patch 笔记/方舟计划.md"
    assert len(subjects(ark_server.vault)) == before + 1


def vault_files(vault) -> dict:
    return {p: p.read_bytes() for p in vault.rglob("*") if p.is_file() and ".git" not in p.parts}


def assert_refused_without_trace(ark_server, tool="patch", **call):
    files, log = vault_files(ark_server.vault), subjects(ark_server.vault)

    result = ark_server.call(tool, **call)

    assert result.is_error
    assert vault_files(ark_server.vault) == files
    assert subjects(ark_server.vault) == log
    return result


def test_find_that_is_not_in_the_note_is_refused_without_trace(ark_server):
    assert_refused_without_trace(ark_server, path="笔记/方舟计划.md", find="不存在的句子", replace="x")


def test_find_that_matches_twice_is_refused_without_trace(ark_server):
    ark_server.text("write", path="笔记/重复.md", content="甲\n乙\n甲\n", mode="create")

    result = assert_refused_without_trace(ark_server, path="笔记/重复.md", find="甲", replace="丙")

    assert "2" in result.content[0].text  # says how many matches


def test_patch_on_a_missing_note_is_refused_without_trace(ark_server):
    assert_refused_without_trace(ark_server, path="笔记/没有.md", find="a", replace="b")


def test_empty_find_is_refused_without_trace(ark_server):
    assert_refused_without_trace(ark_server, path="收件箱.md", find="", replace="x")


STRUCTURED = (
    "# 计划\n\n## 目标\n\n旧目标。\n\n### 细节\n\n旧细节。\n\n## 风险\n\n旧风险。\n"
)


def structured_note(ark_server, path="笔记/结构.md", text=STRUCTURED):
    ark_server.text("write", path=path, content=text, mode="create")


def test_heading_replaces_only_that_sections_content_and_commits(ark_server):
    structured_note(ark_server)

    ark_server.text("patch", path="笔记/结构.md", heading="目标", content="新目标。")

    assert read(ark_server.vault, "笔记/结构.md") == (
        "# 计划\n\n## 目标\n\n新目标。\n\n### 细节\n\n旧细节。\n\n## 风险\n\n旧风险。\n"
    )
    assert subjects(ark_server.vault)[0] == "ark(unknown): patch 笔记/结构.md"


def test_heading_of_the_last_section_runs_to_the_end_of_the_note(ark_server):
    structured_note(ark_server)

    ark_server.text("patch", path="笔记/结构.md", heading="风险", content="新风险。\n第二行。\n")

    assert read(ark_server.vault, "笔记/结构.md") == (
        "# 计划\n\n## 目标\n\n旧目标。\n\n### 细节\n\n旧细节。\n\n## 风险\n\n新风险。\n第二行。\n"
    )


def test_heading_may_be_given_with_its_hashes_to_pick_the_level(ark_server):
    structured_note(ark_server)

    ark_server.text("patch", path="笔记/结构.md", heading="### 细节", content="新细节。")

    assert "### 细节\n\n新细节。\n\n## 风险" in read(ark_server.vault, "笔记/结构.md")


def test_heading_with_the_wrong_level_is_refused_without_trace(ark_server):
    structured_note(ark_server)

    assert_refused_without_trace(ark_server, path="笔记/结构.md", heading="### 目标", content="x")


def test_missing_heading_is_refused_without_trace(ark_server):
    structured_note(ark_server)

    result = assert_refused_without_trace(ark_server, path="笔记/结构.md", heading="不存在", content="x")

    assert "不存在" in result.content[0].text


def test_ambiguous_heading_is_refused_without_trace(ark_server):
    structured_note(ark_server, text="# 甲\n\n一\n\n# 甲\n\n二\n")

    assert_refused_without_trace(ark_server, path="笔记/结构.md", heading="甲", content="x")


def test_a_hash_line_inside_a_code_fence_is_not_a_heading(ark_server):
    structured_note(ark_server, text="## 脚本\n\n```sh\n# 注释\n```\n\n## 尾\n\n结尾。\n")

    ark_server.text("patch", path="笔记/结构.md", heading="脚本", content="无代码。")

    assert read(ark_server.vault, "笔记/结构.md") == "## 脚本\n\n无代码。\n\n## 尾\n\n结尾。\n"


def test_giving_both_forms_or_neither_is_refused_without_trace(ark_server):
    assert_refused_without_trace(
        ark_server, path="收件箱.md", find="待整理", replace="x", heading="收件箱", content="y"
    )
    assert_refused_without_trace(ark_server, path="收件箱.md")
    assert_refused_without_trace(ark_server, path="收件箱.md", find="待整理")


# --- `edits`: several replacements, one call, one commit -----------------------------------

BATCHED = "# 计划\n\n## 目标\n\n旧目标。\n\n## 风险\n\n旧风险。\n\n## 里程碑\n\n旧里程碑。\n"


def batched_note(ark_server, path="笔记/批量.md", text=BATCHED):
    ark_server.text("write", path=path, content=text, mode="create")


def test_edits_replaces_several_places_in_one_commit(ark_server):
    batched_note(ark_server)
    before = len(subjects(ark_server.vault))

    ark_server.text(
        "patch",
        path="笔记/批量.md",
        edits=[
            {"find": "旧目标。", "replace": "新目标。"},
            {"find": "旧风险。", "replace": "新风险。"},
            {"find": "旧里程碑。", "replace": "新里程碑。"},
        ],
    )

    assert read(ark_server.vault, "笔记/批量.md") == (
        "# 计划\n\n## 目标\n\n新目标。\n\n## 风险\n\n新风险。\n\n## 里程碑\n\n新里程碑。\n"
    )
    # One write, one commit: the whole batch is a single undo target.
    assert subjects(ark_server.vault)[0] == "ark(unknown): patch 笔记/批量.md"
    assert len(subjects(ark_server.vault)) == before + 1


def test_edits_honours_expected_hash(ark_server):
    batched_note(ark_server)
    fresh = ark_server.call("read", path="笔记/批量.md").meta["content_hash"]

    ark_server.text(
        "patch",
        path="笔记/批量.md",
        edits=[{"find": "旧目标。", "replace": "新目标。"}],
        expected_hash=fresh,
    )

    assert "新目标。" in read(ark_server.vault, "笔记/批量.md")


def test_edits_with_a_stale_expected_hash_is_refused_without_trace(ark_server):
    batched_note(ark_server)
    stale = ark_server.call("read", path="笔记/批量.md").meta["content_hash"]
    (ark_server.vault / "笔记/批量.md").write_text(
        BATCHED + "\n旁处新增的一行。\n", encoding="utf-8", newline="\n"
    )

    result = assert_refused_without_trace(
        ark_server,
        path="笔记/批量.md",
        edits=[{"find": "旧目标。", "replace": "新目标。"}],
        expected_hash=stale,
    )

    assert "VAULT_CONTENT_CONFLICT:" in result.content[0].text
    assert read(ark_server.vault, "笔记/批量.md") == BATCHED + "\n旁处新增的一行。\n"


def test_one_bad_item_refuses_the_whole_batch_without_trace(ark_server):
    """Every refusal below is a batch-level one: the good items must not land either."""
    batched_note(ark_server)
    good = {"find": "旧目标。", "replace": "新目标。"}

    refused = [
        [good, {"find": "不存在的一句话", "replace": "x"}],  # zero hits
        [good, {"find": "", "replace": "x"}],  # empty find
        [good, {"find": "旧目标。", "replace": "x"}],  # the same span twice: an overlap
        [{"find": "旧目标。\n\n## 风险\n\n旧风险。", "replace": "x"}, {"find": "旧风险。", "replace": "y"}],
    ]
    for edits in refused:
        assert_refused_without_trace(ark_server, path="笔记/批量.md", edits=edits)

    assert read(ark_server.vault, "笔记/批量.md") == BATCHED


def test_a_find_that_matches_twice_needs_near_line_or_a_better_find(ark_server):
    batched_note(ark_server, text="# 甲\n\n重复。\n\n# 乙\n\n重复。\n")

    result = assert_refused_without_trace(
        ark_server, path="笔记/批量.md", edits=[{"find": "重复。", "replace": "改过。"}]
    )

    assert "2" in result.content[0].text
    assert "near_line" in result.content[0].text
    assert read(ark_server.vault, "笔记/批量.md") == "# 甲\n\n重复。\n\n# 乙\n\n重复。\n"


def test_mixing_edits_with_another_form_or_passing_an_empty_batch_is_refused(ark_server):
    batched_note(ark_server)

    assert_refused_without_trace(ark_server, path="笔记/批量.md", edits=[], find="旧目标。", replace="x")
    assert_refused_without_trace(ark_server, path="笔记/批量.md", edits=[], heading="目标", content="x")
    assert_refused_without_trace(ark_server, path="笔记/批量.md", edits=[])
    assert_refused_without_trace(
        ark_server,
        path="笔记/批量.md",
        edits=[{"find": "旧目标。", "replace": "x"}],
        find="旧风险。",
        replace="y",
    )

    assert read(ark_server.vault, "笔记/批量.md") == BATCHED


# --- `near_line`: which of several identical finds ----------------------------------------

TWICE = "# 甲\n\n重复。\n\n# 乙\n\n重复。\n\n# 丙\n\n重复。\n"


def test_near_line_picks_the_occurrence_nearest_that_line(ark_server):
    batched_note(ark_server, text=TWICE)

    ark_server.text(
        "patch", path="笔记/批量.md", edits=[{"find": "重复。", "replace": "改过。", "near_line": 6}]
    )

    # Only the occurrence on line 6 changed; the ones on lines 3 and 9 are untouched.
    assert read(ark_server.vault, "笔记/批量.md") == "# 甲\n\n重复。\n\n# 乙\n\n改过。\n\n# 丙\n\n重复。\n"


def test_near_line_measures_distance_to_the_starts_line(ark_server):
    """The nearest start line wins; two hits starting on one line are not a tie between them."""
    ark_server.text(
        "write",
        path="笔记/批量.md",
        content="# 一\n\n重复。重复。\n\n# 二\n\n重复。\n",
        mode="create",
    )

    ark_server.text(
        "patch", path="笔记/批量.md", edits=[{"find": "重复。", "replace": "改过。", "near_line": 6}]
    )

    assert read(ark_server.vault, "笔记/批量.md") == "# 一\n\n重复。重复。\n\n# 二\n\n改过。\n"


def test_an_equidistant_near_line_tie_is_refused_without_trace(ark_server):
    """Lines 3 and 5 are both two lines from `near_line` 4: the batch must not guess."""
    batched_note(ark_server, text="# 甲\n\n重复。\n\n重复。\n")

    result = assert_refused_without_trace(
        ark_server, path="笔记/批量.md", edits=[{"find": "重复。", "replace": "改过。", "near_line": 4}]
    )

    assert "3" in result.content[0].text and "5" in result.content[0].text
    assert read(ark_server.vault, "笔记/批量.md") == "# 甲\n\n重复。\n\n重复。\n"


def test_near_line_does_not_rescue_a_find_that_is_not_there(ark_server):
    batched_note(ark_server)

    assert_refused_without_trace(
        ark_server, path="笔记/批量.md", edits=[{"find": "不存在", "replace": "x", "near_line": 3}]
    )


# --- the self-heal hint: the closest headings a miss is near ------------------------------


def headings_of(result) -> list[dict]:
    """The `[start_line, end_line]` ranges a refusal text offers, in the order it names them."""
    return [
        {"title": title, "range": [int(start), int(end)]}
        for title, start, end in re.findall(r"`([^`]+)`\s*\[(\d+), (\d+)\]", result.content[0].text)
    ]


def test_a_missing_find_names_the_closest_headings_and_their_ranges(ark_server):
    batched_note(ark_server)  # headings at 1 (计划), 3 (目标), 7 (风险), 11 (里程碑)

    result = assert_refused_without_trace(
        ark_server, path="笔记/批量.md", find="旧风险的对策", replace="x"
    )

    offered = headings_of(result)
    assert offered, result.content[0].text
    assert len(offered) <= 3
    assert offered[0] == {"title": "风险", "range": [7, 10]}  # the closest one comes first
    # Every offered range really is that section's range in this note.
    text_lines = BATCHED.splitlines(keepends=True)
    for entry in offered:
        start, end = entry["range"]
        assert text_lines[start - 1].lstrip("# ").strip() == entry["title"]
    assert "read" in result.content[0].text  # and how to get there


def test_a_missing_heading_names_the_closest_headings_and_their_ranges(ark_server):
    batched_note(ark_server)

    result = assert_refused_without_trace(ark_server, path="笔记/批量.md", heading="风险与对策", content="x")

    offered = headings_of(result)
    assert offered[0] == {"title": "风险", "range": [7, 10]}


def test_a_note_without_headings_gets_no_empty_hint_block(ark_server):
    ark_server.text("write", path="笔记/无标题.md", content="只有一句话。\n", mode="create")

    result = assert_refused_without_trace(ark_server, path="笔记/无标题.md", find="没有的东西", replace="x")

    assert not headings_of(result)
    # No empty "closest headings" block: the refusal says what to do, not a bare list title.
    assert "最接近" not in result.content[0].text


def test_edits_keeps_a_crlf_note_on_crlf(ark_server):
    """A caller sends `\\n`; the note's own line endings survive both the finding and the write."""
    crlf = "---\r\ntitle: 行尾\r\n---\r\n# 计划\r\n\r\n旧目标。\r\n\r\n旧风险。\r\n"
    (ark_server.vault / "笔记/行尾.md").write_bytes(crlf.encode("utf-8"))

    ark_server.text(
        "patch",
        path="笔记/行尾.md",
        edits=[
            {"find": "旧目标。", "replace": "新目标。"},
            # A multi-line find is sent with `\n` and must still locate CRLF text.
            {"find": "旧风险。", "replace": "新风险。"},
        ],
    )

    written = (ark_server.vault / "笔记/行尾.md").read_bytes().decode("utf-8")
    assert written == crlf.replace("旧目标。", "新目标。").replace("旧风险。", "新风险。")
    assert "\n" not in written.replace("\r\n", "")  # every line ending is still CRLF


def test_edits_locates_a_multi_line_find_in_a_crlf_note(ark_server):
    crlf = "# 甲\r\n\r\n第一行。\r\n第二行。\r\n"
    (ark_server.vault / "笔记/多行.md").write_bytes(crlf.encode("utf-8"))

    ark_server.text(
        "patch",
        path="笔记/多行.md",
        edits=[{"find": "第一行。\n第二行。", "replace": "合并成一行。"}],
    )

    assert (ark_server.vault / "笔记/多行.md").read_bytes().decode("utf-8") == "# 甲\r\n\r\n合并成一行。\r\n"


def test_edits_normalises_a_multi_line_replacement_to_the_notes_line_endings(ark_server):
    crlf = "# 甲\r\n\r\n旧。\r\n"
    (ark_server.vault / "笔记/换行.md").write_bytes(crlf.encode("utf-8"))

    ark_server.text(
        "patch", path="笔记/换行.md", edits=[{"find": "旧。", "replace": "第一行。\n第二行。"}]
    )

    assert (ark_server.vault / "笔记/换行.md").read_bytes().decode("utf-8") == "# 甲\r\n\r\n第一行。\r\n第二行。\r\n"
