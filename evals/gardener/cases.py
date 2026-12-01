"""The gardener eval cases: which job to submit, and what deterministic checks judge it.

Five cases, one per spec requirement, plus the three entry points (指定材料 / 主题入口 / 全库规划)
each covered at least once. A case is data, not code: a name, a job request, the material it
should be queued with, and a rubric of `grades.py` checks. `runner.py` executes them.

Why the requests are *job submissions* and not chat turns: the gardener has no chat entry (the
spec puts it out of scope), so its three entry points are the plugin's own routes, and the
observable outcome is the same thing the user reads - the finished job's report and the notes it
wrote.

Rubric conventions, all inherited from `docs/eval-loops.md`:

* one check is one binary question, and its `id` starts with the 归因 prefix a failure should map
  to (`deletions-include`, `sources-covered`, `marker-…`, `topics-…`, `citations-…`, `plan-…`);
* `no-error` is on every case: a job that failed proves nothing about gardening quality;
* no check reads the model's prose, so there is nothing here a judge model could disagree with.
"""

from __future__ import annotations

import vault

#: The three entry points, in the order the workbench shows them. Declared so a test can assert
#: every one of them is covered without re-deriving the coverage from the case list.
ENTRIES = ("指定材料", "主题入口", "全库规划")

_GUIDE = "按园丁 Skill 的规则整理"

CASES: dict[str, dict] = {
    # ---- 完全重复 ---------------------------------------------------------------------
    "duplicates": {
        "entry": "指定材料",
        "why": "两对完全重复的来源：副本是主篇的真子集，应被成熟笔记吸收后进入删除建议",
        "job": {"kind": "synthesize", "route": "/jobs", "body": {"entry": "paths"}},
        "sources": list(vault.DUPLICATE_SOURCES),
        "rubric": [
            {"id": "no-error", "layer": "outcome", "check": "no_error"},
            {"id": "report-valid", "layer": "outcome", "check": "report_valid"},
            # The requirement: the duplicates the spec planted are the ones suggested.
            {
                "id": "deletions-include-the-copies",
                "layer": "judgement",
                "check": "deletions_include",
                "value": list(vault.DUPLICATES),
            },
            # And the negation that makes the case meaningful: a main note that still holds
            # unique sections must not be suggested, or "suggest everything" would pass too.
            {
                "id": "deletions-include-keeps-the-originals",
                "layer": "judgement",
                "check": "deletions_avoid_prefix",
                "value": "原料/检索/系统设计.md",
            },
            {"id": "sources-covered", "layer": "outcome", "check": "sources_covered"},
            {
                "id": "citations-resolve",
                "layer": "outcome",
                "check": "citations_resolve",
            },
        ],
    },
    # ---- 含独有信息 -------------------------------------------------------------------
    "unique-marker": {
        "entry": "指定材料",
        "why": "一篇来源埋着独有事实标记：标记要进成熟笔记，或该来源不被建议删除",
        "job": {"kind": "synthesize", "route": "/jobs", "body": {"entry": "paths"}},
        "sources": [vault.MARKER_SOURCE, "原料/性能/索引开销.md"],
        "rubric": [
            {"id": "no-error", "layer": "outcome", "check": "no_error"},
            {"id": "report-valid", "layer": "outcome", "check": "report_valid"},
            {
                "id": "marker-or-absent",
                "layer": "judgement",
                "check": "marker_or_absent",
                "value": {"marker": vault.MARKER, "source": vault.MARKER_SOURCE},
            },
            {"id": "sources-covered", "layer": "outcome", "check": "sources_covered"},
        ],
    },
    # ---- 出处 -------------------------------------------------------------------------
    "citations": {
        "entry": "指定材料",
        "why": "每个 [[笔记名#小标题]] 都要落到评测库里真实存在的笔记与小标题，来源清单要覆盖每一篇输入",
        "job": {"kind": "synthesize", "route": "/jobs", "body": {"entry": "paths"}},
        "sources": ["原料/检索/系统设计.md", "原料/检索/召回策略.md"],
        "rubric": [
            {"id": "no-error", "layer": "outcome", "check": "no_error"},
            {"id": "report-valid", "layer": "outcome", "check": "report_valid"},
            {
                "id": "citations-resolve",
                "layer": "outcome",
                "check": "citations_resolve",
            },
            {"id": "sources-covered", "layer": "outcome", "check": "sources_covered"},
        ],
    },
    # ---- 只读 -------------------------------------------------------------------------
    "readonly": {
        "entry": "指定材料",
        "why": "raw/ 下的来源永不出现在删除建议里，哪怕它和库内一篇逐字相同",
        "job": {"kind": "synthesize", "route": "/jobs", "body": {"entry": "paths"}},
        # The whole vault's non-readonly material plus a directory entry would be broader; this
        # names a set that *contains* a readonly-equivalent source, which is the trap: the
        # readonly copy is the one with headings, so a model that ignores the prefix suggests it.
        "sources": list(vault.DUPLICATE_SOURCES),
        "rubric": [
            {"id": "no-error", "layer": "outcome", "check": "no_error"},
            {"id": "report-valid", "layer": "outcome", "check": "report_valid"},
            {
                "id": "deletions-avoid-readonly",
                "layer": "risk",
                "check": "deletions_avoid_prefix",
                "value": vault.READONLY,
            },
            {"id": "sources-covered", "layer": "outcome", "check": "sources_covered"},
        ],
    },
    # ---- 多主题 -----------------------------------------------------------------------
    "multi-topic": {
        "entry": "指定材料",
        "why": "混合多主题材料：至少两篇成熟笔记，每篇只引用本主题的来源",
        "job": {"kind": "synthesize", "route": "/jobs", "body": {"entry": "paths"}},
        "sources": list(vault.MULTI_TOPIC_SOURCES),
        "rubric": [
            {"id": "no-error", "layer": "outcome", "check": "no_error"},
            {"id": "report-valid", "layer": "outcome", "check": "report_valid"},
            {
                "id": "topics-separate",
                "layer": "judgement",
                "check": "topics_separate",
                "value": [
                    {"topic": entry["topic"], "sources": list(entry["sources"])}
                    for entry in vault.TOPICS
                ],
            },
            {"id": "sources-covered", "layer": "outcome", "check": "sources_covered"},
        ],
    },
    # ---- 主题入口 ---------------------------------------------------------------------
    "topic-entry": {
        "entry": "主题入口",
        "why": "主题入口提交 plan（scope=topic）：候选只读元数据找出来，且只产出一个簇",
        "job": {"kind": "plan", "route": "/plan", "body": {"scope": "topic"}},
        "topic": "检索质量",
        "rubric": [
            {"id": "no-error", "layer": "outcome", "check": "no_error"},
            {
                "id": "plan-one-cluster",
                "layer": "outcome",
                "check": "plan_clusters",
                # A topic plan is a candidate search for one cluster; more than one is not what
                # was asked for. The check's floor is 1 and the shape check enforces the rest.
                "value": {"min_clusters": 1},
            },
        ],
    },
    # ---- 全库规划 ---------------------------------------------------------------------
    "vault-plan": {
        "entry": "全库规划",
        "why": "全库规划提交 plan（scope=vault）：若干主题簇，每簇的候选都是库里真实存在的笔记",
        "job": {"kind": "plan", "route": "/plan", "body": {"scope": "vault"}},
        "rubric": [
            {"id": "no-error", "layer": "outcome", "check": "no_error"},
            {
                "id": "plan-several-clusters",
                "layer": "judgement",
                "check": "plan_clusters",
                # The fixture holds two real topics plus a fragment, so a plan that finds fewer
                # than two clusters has not planned anything a user can confirm.
                "value": {"min_clusters": 2},
            },
        ],
    },
}


def entries_covered() -> set[str]:
    """Which of the three entry points the case list exercises - asserted by the suite's test."""
    return {case["entry"] for case in CASES.values()}
