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
