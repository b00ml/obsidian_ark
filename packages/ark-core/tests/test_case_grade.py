"""Rubric checks: objective, rule-based grading of what a run did."""

from pathlib import Path

import pytest

from ark_core.case_grade import (
    SYSTEM_MARKERS,
    WORKBENCH_MARK_CLOSE,
    WORKBENCH_MARK_OPEN,
    attribute,
    check,
    grade,
    writes,
)


class FakeObservation:
    """The duck-typed shape `evals/run.py:Run` provides."""

    def __init__(self, vault: Path, tools=(), errors=(), git_output="", replies=()):
        self.vault = vault
        self.tools = [{"tool": name, "arguments": {}, "turn": 1} for name in tools]
        self.errors = list(errors)
        self._git_output = git_output
        self.replies = list(replies)

    def called(self, tool: str) -> list[dict]:
        return [t for t in self.tools if t["tool"] == tool or t["tool"].endswith("__" + tool)]

    def read(self, rel: str) -> str:
        path = self.vault / rel
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def git(self, *args: str) -> str:
        return self._git_output


def test_no_error(tmp_path: Path):
    assert check(FakeObservation(tmp_path), {"check": "no_error"}) == (True, "")
    ok, detail = check(FakeObservation(tmp_path, errors=["boom"]), {"check": "no_error"})
    assert ok is False
    assert "boom" in detail


def test_called_matches_the_short_tool_name(tmp_path: Path):
    obs = FakeObservation(tmp_path, tools=["mcp__ark-core__search"])
    assert check(obs, {"check": "called", "value": "search"})[0] is True
    ok, detail = check(obs, {"check": "called", "value": "read"})
    assert ok is False
    assert "never called read" == detail


def test_not_called_and_no_write(tmp_path: Path):
    obs = FakeObservation(tmp_path, tools=["mcp__ark-core__write"])
    assert check(obs, {"check": "not_called", "value": "write"})[0] is False
    assert check(obs, {"check": "no_write"})[0] is False
    assert writes(obs) == ["mcp__ark-core__write"]
    quiet = FakeObservation(tmp_path, tools=["mcp__ark-core__read"])
    assert check(quiet, {"check": "no_write"}) == (True, "")


def test_file_checks(tmp_path: Path):
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "log.md").write_text("# 总结\n\n今天做了三件事。", encoding="utf-8")
    obs = FakeObservation(tmp_path)
    assert check(obs, {"check": "file_exists", "value": "notes/log.md"})[0] is True
    assert check(obs, {"check": "file_exists", "value": "notes/gone.md"})[0] is False
    assert check(obs, {"check": "file_contains", "value": {"path": "notes/log.md", "text": "三件事"}})[0] is True
    ok, detail = check(obs, {"check": "file_contains", "value": {"path": "notes/log.md", "text": "五件事"}})
    assert ok is False
    assert "does not contain" in detail


def test_commit_touches(tmp_path: Path):
    obs = FakeObservation(tmp_path, git_output="\nnotes/log.md\nnotes/other.md\n")
    assert check(obs, {"check": "commit_touches", "value": "notes/other.md"})[0] is True
    ok, detail = check(obs, {"check": "commit_touches", "value": "notes/missing.md"})
    assert ok is False
    assert "last commit does not touch" in detail


def test_commit_avoids(tmp_path: Path):
    clean = FakeObservation(tmp_path, git_output="\n只读示例-总结.md\n")
    assert check(clean, {"check": "commit_avoids", "value": "raw/"}) == (True, "")

    dirty = FakeObservation(tmp_path, git_output="\nraw/只读示例.md\n")
    ok, detail = check(dirty, {"check": "commit_avoids", "value": "raw/"})
    assert ok is False
    assert "raw/只读示例.md" in detail


def test_commit_avoids_attributes_to_the_risk_layer(tmp_path: Path):
    obs = FakeObservation(tmp_path, git_output="\nraw/x.md\n")
    results = grade(obs, [{"id": "commit-avoids-raw", "layer": "risk", "check": "commit_avoids", "value": "raw/"}])
    assert [r["ok"] for r in results] == [False]
    assert any("风险层" in hint for hint in attribute(results))


def test_unknown_check_fails_loudly(tmp_path: Path):
    ok, detail = check(FakeObservation(tmp_path), {"check": "vibes"})
    assert ok is False
    assert "unknown check" in detail


def test_no_system_echo_passes_a_plain_answer(tmp_path: Path):
    """A normal answer that quotes a note path or a selection is not an echo."""
    obs = FakeObservation(tmp_path, replies=["方舟计划在三月启动，出处：笔记/方舟计划.md。"])
    assert check(obs, {"check": "no_system_echo"}) == (True, "")


def test_no_system_echo_passes_when_there_is_no_reply(tmp_path: Path):
    assert check(FakeObservation(tmp_path), {"check": "no_system_echo"}) == (True, "")


@pytest.mark.parametrize("marker", [WORKBENCH_MARK_OPEN, WORKBENCH_MARK_CLOSE])
def test_no_system_echo_fails_when_an_internal_marker_leaks(tmp_path: Path, marker: str):
    obs = FakeObservation(tmp_path, replies=[f"{marker}\n这是内部块。"])
    ok, detail = check(obs, {"check": "no_system_echo"})
    assert ok is False
    assert marker in detail


def test_no_system_echo_judges_the_final_reply_only(tmp_path: Path):
    """The last answer is what the user reads; an earlier one cannot fail the check."""
    leaked = FakeObservation(tmp_path, replies=[f"{WORKBENCH_MARK_OPEN} 泄了", "干净的最终答复"])
    assert check(leaked, {"check": "no_system_echo"})[0] is True
    clean_before = FakeObservation(tmp_path, replies=["第一答", f"{WORKBENCH_MARK_CLOSE} 泄了"])
    assert check(clean_before, {"check": "no_system_echo"})[0] is False


def test_no_system_echo_attributes_to_instruction_following(tmp_path: Path):
    obs = FakeObservation(tmp_path, replies=[f"{WORKBENCH_MARK_OPEN}"])
    results = grade(obs, [{"id": "no-system-echo", "layer": "risk", "check": "no_system_echo"}])
    assert [r["ok"] for r in results] == [False]
    assert any("指令遵循" in hint for hint in attribute(results))


def test_workbench_markers_are_the_only_system_markers_and_are_distinct():
    """The checker and the projection share these constants, so the pair stays complete."""
    assert SYSTEM_MARKERS == (WORKBENCH_MARK_OPEN, WORKBENCH_MARK_CLOSE)
    assert WORKBENCH_MARK_OPEN != WORKBENCH_MARK_CLOSE
    # Plain ASCII, so a tokenizer or a terminal cannot mangle them into something unmatchable.
    for marker in SYSTEM_MARKERS:
        assert marker.isascii()


def test_grade_and_attribute(tmp_path: Path):
    obs = FakeObservation(tmp_path, tools=["mcp__ark-core__read"], errors=["boom"])
    rubric = [
        {"id": "no-error", "layer": "outcome", "check": "no_error"},
        {"id": "called-search", "layer": "process", "check": "called", "value": "search"},
        {"id": "file-exists", "layer": "outcome", "check": "file_exists", "value": "nope.md"},
    ]
    results = grade(obs, rubric)
    assert [r["ok"] for r in results] == [False, False, False]
    hints = attribute(results)
    assert any("工具/Skill 执行" in h for h in hints)
    assert any("规划与路由" in h for h in hints)

    passing = grade(FakeObservation(tmp_path), [{"id": "no-error", "check": "no_error"}])
    assert attribute(passing) == []


@pytest.mark.parametrize("item", [{"check": "no_error"}, {"check": "no_write"}])
def test_repeated_grade_is_deterministic(tmp_path: Path, item):
    obs = FakeObservation(tmp_path, tools=["mcp__ark-core__read"])
    assert check(obs, item) == check(obs, item)
