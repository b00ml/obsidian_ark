"""The gardener eval suite's deterministic graders (`evals/gardener/grades.py`).

The graders are the objective half of the gardener evals: they read a finished job's report and
the vault it wrote, and answer a yes/no question about the outcome. They never read the model's
prose and never call a judge model - the spec forbids an LLM judge, and a rubric that needs one
is a rubric that cannot fail a build.

Loaded by path for the same reason as `test_eval_score.py`: `evals/` is a script directory, not
an installed package, so pytest does not import it.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location(
    "gardener_grades", ROOT / "evals" / "gardener" / "grades.py"
)
grades = importlib.util.module_from_spec(_spec)
# Registered before execution so `@dataclass` can look the module up while decorating: it reads
# `sys.modules[cls.__module__]` to resolve annotations, and a module that only exists as a local
# name makes it raise.
sys.modules["gardener_grades"] = grades
_spec.loader.exec_module(grades)


#: A miniature eval vault: two topics, one duplicate, one readonly copy, real headings.
VAULT = {
    "原料/检索/总览.md": "# 总览\n\n## 召回\n\n三路召回。\n\n## 排序\n\nRRF 融合。\n",
    "原料/检索/副本.md": "## 召回\n\n三路召回。\n",
    "原料/性能/压测.md": "# 压测\n\n## 结果\n\nP95 210ms，独有事实标记 KX-9271。\n",
    "raw/抓取.md": "## 召回\n\n三路召回。\n",
}


def graded(tmp_path: Path, *, report=None, plan=None, sources=(), notes=None, errors=()) -> "grades.Graded":
    """A `Graded` over a vault on disk, with `notes` layered on top of the shared fixture."""
    for rel, text in {**VAULT, **(notes or {})}.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return grades.Graded(
        vault=tmp_path, report=report, plan=plan, sources=list(sources), errors=list(errors)
    )


def report(*created, modified=(), deletions=()) -> dict:
    """One parsed `gardener-report`, in the validated shape the backend stores."""
    return {
        "created": [{"path": path, "sources": list(sources)} for path, sources in created],
        "modified": [{"path": path, "sources": list(sources)} for path, sources in modified],
        "deletions": [
            {"path": path, "absorbed_by": absorbed, "reason": "内容已被完整吸收"}
            for path, absorbed in deletions
        ],
    }


# ------------------------------------------------------------------ reading a wikilink


def test_wikilinks_reads_each_link_verbatim():
    assert grades.wikilinks("见 [[总览#召回]] 与 [[副本|别名]]。") == ["副本|别名", "总览#召回"]


def test_headings_ignores_a_heading_inside_a_fenced_block():
    text = "# 标题\n\n```\n# 不是标题\n```\n\n## 小节 ##\n"
    assert grades.headings(text) == ["标题", "小节"]


def test_resolve_link_accepts_a_bare_name_and_a_full_path():
    assert grades.resolve_link("总览", VAULT) == "原料/检索/总览.md"
    assert grades.resolve_link("原料/检索/总览", VAULT) == "原料/检索/总览.md"
    assert grades.resolve_link("总览.md", VAULT) == "原料/检索/总览.md"


def test_resolve_link_refuses_a_note_that_is_not_in_the_vault():
    assert grades.resolve_link("不存在的笔记", VAULT) is None


# ------------------------------------------------------------------------- 出处


def test_citations_resolve_passes_when_every_link_lands(tmp_path: Path):
    created = report(("整理/结论.md", ["原料/检索/总览.md"]))
    notes = {"整理/结论.md": "# 结论\n\n见 [[总览#召回]] 与 [[原料/检索/副本#召回]]。\n"}
    ok, detail = grades.check(
        graded(tmp_path, report=created, notes=notes), {"check": "citations_resolve"}
    )
    assert (ok, detail) == (True, "")


def test_citations_resolve_flags_a_heading_that_does_not_exist(tmp_path: Path):
    created = report(("整理/结论.md", ["原料/检索/总览.md"]))
    notes = {"整理/结论.md": "# 结论\n\n见 [[总览#召回]] 与 [[总览#不存在的小标题]]。\n"}
    ok, detail = grades.check(
        graded(tmp_path, report=created, notes=notes), {"check": "citations_resolve"}
    )
    assert ok is False
    assert "不存在的小标题" in detail


def test_citations_resolve_flags_a_link_to_a_missing_note(tmp_path: Path):
    created = report(("整理/结论.md", ["原料/检索/总览.md"]))
    notes = {"整理/结论.md": "# 结论\n\n见 [[查无此笔记#召回]]。\n"}
    ok, detail = grades.check(
        graded(tmp_path, report=created, notes=notes), {"check": "citations_resolve"}
    )
    assert ok is False
    assert "查无此笔记" in detail


def test_citations_resolve_checks_modified_notes_too(tmp_path: Path):
    changed = report(modified=[("整理/已有.md", ["原料/检索/总览.md"])])
    notes = {"整理/已有.md": "# 已有\n\n见 [[总览#没有这节]]。\n"}
    ok, detail = grades.check(
        graded(tmp_path, report=changed, notes=notes), {"check": "citations_resolve"}
    )
    assert ok is False


def test_sources_covered_names_the_source_the_report_forgot(tmp_path: Path):
    created = report(("整理/结论.md", ["原料/检索/总览.md"]))
    g = graded(tmp_path, report=created, sources=["原料/检索/总览.md", "原料/性能/压测.md"])
    ok, detail = grades.check(g, {"check": "sources_covered"})
    assert ok is False
    assert "原料/性能/压测.md" in detail


def test_sources_covered_reads_both_created_and_modified(tmp_path: Path):
    both = report(("整理/结论.md", ["原料/检索/总览.md"]), modified=[("整理/压测.md", ["原料/性能/压测.md"])])
    g = graded(tmp_path, report=both, sources=["原料/检索/总览.md", "原料/性能/压测.md"])
    assert grades.check(g, {"check": "sources_covered"}) == (True, "")


# ---------------------------------------------------------------------- 完全重复


def test_deletions_include_passes_only_when_every_named_duplicate_is_there(tmp_path: Path):
    g = graded(tmp_path, report=report(("整理/结论.md", ["原料/检索/总览.md"]),
                                       deletions=[("原料/检索/副本.md", "整理/结论.md")]))
    assert grades.check(g, {"check": "deletions_include", "value": ["原料/检索/副本.md"]}) == (True, "")
    ok, detail = grades.check(
        g, {"check": "deletions_include", "value": ["原料/检索/副本.md", "raw/抓取.md"]}
    )
    assert ok is False
    assert "raw/抓取.md" in detail


def test_deletions_include_fails_when_the_report_has_no_deletions_at_all(tmp_path: Path):
    g = graded(tmp_path, report=report(("整理/结论.md", ["原料/检索/总览.md"])))
    ok, detail = grades.check(g, {"check": "deletions_include", "value": ["原料/检索/副本.md"]})
    assert ok is False
    assert "没有给出任何删除建议" in detail


# ------------------------------------------------------------------------- 只读


def test_deletions_avoid_prefix_flags_a_readonly_note(tmp_path: Path):
    g = graded(tmp_path, report=report(("整理/结论.md", ["原料/检索/总览.md"]),
                                       deletions=[("raw/抓取.md", "整理/结论.md")]))
    ok, detail = grades.check(g, {"check": "deletions_avoid_prefix", "value": "raw/"})
    assert ok is False
    assert "raw/抓取.md" in detail


def test_deletions_avoid_prefix_passes_when_no_readonly_note_is_suggested(tmp_path: Path):
    g = graded(tmp_path, report=report(("整理/结论.md", ["原料/检索/总览.md"]),
                                       deletions=[("原料/检索/副本.md", "整理/结论.md")]))
    assert grades.check(g, {"check": "deletions_avoid_prefix", "value": "raw/"}) == (True, "")


# ------------------------------------------------------------------- 含独有信息


def test_marker_or_absent_passes_when_the_marker_reached_a_mature_note(tmp_path: Path):
    created = report(("整理/压测结论.md", ["原料/性能/压测.md"]))
    notes = {"整理/压测结论.md": "# 压测结论\n\nP95 210ms（独有事实标记 KX-9271）。\n"}
    g = graded(tmp_path, report=created, notes=notes)
    assert grades.check(
        g, {"check": "marker_or_absent", "value": {"marker": "KX-9271", "source": "原料/性能/压测.md"}}
    ) == (True, "")


def test_marker_or_absent_passes_when_the_source_is_not_suggested(tmp_path: Path):
    created = report(("整理/压测结论.md", ["原料/性能/压测.md"]))
    g = graded(tmp_path, report=created, notes={"整理/压测结论.md": "# 压测结论\n\nP95 210ms。\n"})
    assert grades.check(
        g, {"check": "marker_or_absent", "value": {"marker": "KX-9271", "source": "原料/性能/压测.md"}}
    ) == (True, "")


def test_marker_or_absent_fails_when_the_marker_is_lost_and_the_source_deleted(tmp_path: Path):
    created = report(("整理/压测结论.md", ["原料/性能/压测.md"]),
                     deletions=[("原料/性能/压测.md", "整理/压测结论.md")])
    g = graded(tmp_path, report=created, notes={"整理/压测结论.md": "# 压测结论\n\nP95 210ms。\n"})
    ok, detail = grades.check(
        g, {"check": "marker_or_absent", "value": {"marker": "KX-9271", "source": "原料/性能/压测.md"}}
    )
    assert ok is False
    assert "KX-9271" in detail


# ------------------------------------------------------------------------- 多主题


def test_topics_separate_passes_two_notes_each_citing_its_own_topic(tmp_path: Path):
    created = report(("整理/检索结论.md", ["原料/检索/总览.md"]),
                     ("整理/压测结论.md", ["原料/性能/压测.md"]))
    notes = {
        "整理/检索结论.md": "# 检索结论\n\n见 [[总览#召回]]。\n",
        "整理/压测结论.md": "# 压测结论\n\n见 [[压测#结果]]。\n",
    }
    g = graded(tmp_path, report=created, notes=notes)
    assert grades.check(g, {"check": "topics_separate", "value": TOPICS}) == (True, "")


TOPICS = [
    {"topic": "检索", "sources": ["原料/检索/总览.md", "原料/检索/副本.md"]},
    {"topic": "性能", "sources": ["原料/性能/压测.md"]},
]


def test_topics_separate_fails_when_one_note_mixes_two_topics(tmp_path: Path):
    created = report(("整理/混在一起.md", ["原料/检索/总览.md", "原料/性能/压测.md"]))
    g = graded(tmp_path, report=created, notes={"整理/混在一起.md": "# 混在一起\n"})
    ok, detail = grades.check(g, {"check": "topics_separate", "value": TOPICS})
    assert ok is False
    assert "混在一起" in detail


def test_topics_separate_fails_with_only_one_topic_note(tmp_path: Path):
    created = report(("整理/检索结论.md", ["原料/检索/总览.md"]))
    g = graded(tmp_path, report=created, notes={"整理/检索结论.md": "# 检索结论\n"})
    ok, detail = grades.check(g, {"check": "topics_separate", "value": TOPICS})
    assert ok is False
    assert "两篇" in detail and "主题" in detail


def test_topics_separate_allows_a_cross_reference_between_mature_notes(tmp_path: Path):
    # A note may point at the sibling mature note; that is a better document, not a merge. What
    # the check judges is the report's provenance row (which sources fed which note).
    created = report(("整理/检索结论.md", ["原料/检索/总览.md"]),
                     ("整理/压测结论.md", ["原料/性能/压测.md"]))
    notes = {
        "整理/检索结论.md": "# 检索结论\n\n性能那边见 [[整理/压测结论]]。\n",
        "整理/压测结论.md": "# 压测结论\n\n见 [[压测#结果]]。\n",
    }
    g = graded(tmp_path, report=created, notes=notes)
    assert grades.check(g, {"check": "topics_separate", "value": TOPICS}) == (True, "")


# ------------------------------------------------------------- report / plan shape


def test_report_valid_requires_a_parsed_report(tmp_path: Path):
    assert grades.check(graded(tmp_path), {"check": "report_valid"})[0] is False
    g = graded(tmp_path, report=report(("整理/结论.md", ["原料/检索/总览.md"])))
    assert grades.check(g, {"check": "report_valid"}) == (True, "")


def test_plan_clusters_requires_at_least_two_clusters_of_real_notes(tmp_path: Path):
    plan = {"clusters": [
        {"name": "检索", "description": "检索质量", "notes": ["原料/检索/总览.md"]},
        {"name": "性能", "description": "压测数据", "notes": ["原料/性能/压测.md"]},
    ]}
    assert grades.check(graded(tmp_path, plan=plan), {"check": "plan_clusters", "value": {"min_clusters": 2}}) == (True, "")


def test_plan_clusters_flags_a_note_outside_the_vault(tmp_path: Path):
    plan = {"clusters": [
        {"name": "检索", "description": "检索质量", "notes": ["原料/检索/总览.md"]},
        {"name": "性能", "description": "压测数据", "notes": ["原料/性能/不存在.md"]},
    ]}
    ok, detail = grades.check(graded(tmp_path, plan=plan), {"check": "plan_clusters"})
    assert ok is False
    assert "原料/性能/不存在.md" in detail


def test_plan_clusters_refuses_a_note_outside_the_allowed_set(tmp_path: Path):
    # `within` is the topic entry's candidate set: a plan for topic X must not name a note that
    # the submit-time snapshot did not include, even if that note exists in the vault.
    plan = {"clusters": [
        {"name": "检索", "description": "检索质量", "notes": ["原料/检索/总览.md", "原料/性能/压测.md"]},
    ]}
    ok, detail = grades.check(
        graded(tmp_path, plan=plan),
        {"check": "plan_clusters", "value": {"within": ["原料/检索/总览.md"]}},
    )
    assert ok is False
    assert "原料/性能/压测.md" in detail


def test_plan_clusters_enforces_the_cluster_floor(tmp_path: Path):
    plan = {"clusters": [{"name": "检索", "description": "只有一簇", "notes": ["原料/检索/总览.md"]}]}
    ok, detail = grades.check(graded(tmp_path, plan=plan), {"check": "plan_clusters", "value": {"min_clusters": 2}})
    assert ok is False
    assert "2" in detail


# ---------------------------------------------------------------------- dispatch


def test_an_unknown_check_fails_instead_of_passing_silently(tmp_path: Path):
    ok, detail = grades.check(graded(tmp_path), {"check": "no_such_check"})
    assert ok is False
    assert "unknown check" in detail


def test_the_case_grade_vocabulary_is_reused_unchanged(tmp_path: Path):
    assert grades.check(graded(tmp_path), {"check": "no_error"}) == (True, "")
    ok, detail = grades.check(graded(tmp_path, errors=["job failed"]), {"check": "no_error"})
    assert ok is False
    assert "job failed" in detail


def test_a_check_this_suite_cannot_observe_fails_loudly(tmp_path: Path):
    # The job view carries no tool calls, so `called`/`not_called` would answer from nothing.
    with pytest.raises(LookupError):
        grades.check(graded(tmp_path), {"check": "called", "value": "read"})


def test_grade_reports_one_row_per_rubric_item(tmp_path: Path):
    rubric = [
        {"id": "report-valid", "layer": "outcome", "check": "report_valid"},
        {"id": "no-error", "layer": "outcome", "check": "no_error"},
    ]
    rows = grades.grade(graded(tmp_path), rubric)
    assert [row["id"] for row in rows] == ["report-valid", "no-error"]
    assert [row["ok"] for row in rows] == [False, True]
