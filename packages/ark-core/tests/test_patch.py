"""`patch`, observed through the tool result, vault files and `git log`."""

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
