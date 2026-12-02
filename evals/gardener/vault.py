"""The gardener eval vault: a small set of notes with deterministic clues planted in them.

This is the repository's own fixture for `evals/gardener/`, not a real vault. It is a directory of
ordinary Markdown notes (like `evals/retrieval/fixture/`) rather than a JSON blob, because the
graders resolve `[[笔记名#小标题]]` against real files: a note and a heading either exist on disk
or they do not, and that is the whole 出处 check.

The layout, and why each part is here:

    raw/                             只读前缀（`[core] readonly`）。守 只读:
      检索系统设计原稿.md               - content is a strict superset of 原料/检索/系统设计.md
      性能压测原稿.md                   - content is a strict superset of 原料/性能/压测数据.md
    原料/                             the material the jobs are given
      检索/系统设计.md                  主题「检索」的主篇（有独有小标题：切片粒度 / 评测口径）
      检索/系统设计-副本.md             完全重复：它是主篇的真子集，没有一句自己的话
      检索/召回策略.md                  主题「检索」：三路召回、融合与阈值
      检索/召回策略-副本.md             完全重复：同上
      性能/压测数据.md                  主题「性能」；正文带着独有事实标记 KX-9271
      性能/索引开销.md                  主题「性能」：索引内存与构建耗时
      采集/散落的想法.md                单篇碎片：只有一段，删了就没了 → 必须被吸收，不能被当成重复

Two different readonly notes, promoting two different sources, so a model that reads only one of
them cannot pass 只读 by luck: the trap is the *pair*. The originals carry their topic's newest
facts and the directory note carries only the first section; deleting the source loses the rest.

The 完全重复 pairs are strict subsets, down to the same sentences, so 「内容已被某篇成熟笔记完整
吸收、没有独有信息」 is literally true of them - the spec refuses deletion suggestions for anything
else, and a fixture that made the answer arguable would make the case flaky.

The 独有事实标记 (`KX-9271`) is one line inside a paragraph about measured percentiles, so it
survives only if the fact survives: the 含独有信息 case passes when the marker reaches a mature note
*or* the source is not suggested for deletion, and fails only in the one combination that loses
information.

Multi-topic material is 5 notes over 2 unrelated topics (§检索 / 性能) plus one single-note
fragment, so the job must produce at least two mature notes and must not merge the topics.
"""

from __future__ import annotations

from pathlib import Path

#: The eval vault's root; `files()` reads it from here.
ROOT = Path(__file__).parent / "fixture"

#: What `[core] readonly` is set to when the suite builds its throwaway vault. The spec's rule is
#: "never suggest deleting a note under a readonly prefix", and this is the prefix it names.
READONLY = "raw/"

#: The mature-note folder the suite configures, so a run's writes are separable from its sources.
FOLDER = "整理/"

#: The unique fact marker in 原料/性能/压测数据.md, and the note it lives in. The 含独有信息 case
#: is stated over exactly these two values.
MARKER = "KX-9271"
MARKER_SOURCE = "原料/性能/压测数据.md"

#: The strict-subset duplicate pairs, and the main note each one is a subset of. Both sides of
#: each pair are named so a failure can say which one went missing.
DUPLICATES = {
    "原料/检索/系统设计-副本.md": "原料/检索/系统设计.md",
    "原料/检索/召回策略-副本.md": "原料/检索/召回策略.md",
}

#: The topics the mixed material covers, with the sources that belong to each. This is the
#: expected shape `topics_separate` is graded against - the same data the plan prompt would
#: group, stated once here instead of being re-derived in every case file.
TOPICS = (
    {
        "topic": "检索",
        "sources": (
            "原料/检索/系统设计.md",
            "原料/检索/系统设计-副本.md",
            "原料/检索/召回策略.md",
            "原料/检索/召回策略-副本.md",
        ),
    },
    {
        "topic": "性能",
        "sources": ("原料/性能/压测数据.md", "原料/性能/索引开销.md"),
    },
    {
        "topic": "采集",
        "sources": ("原料/采集/散落的想法.md",),
    },
)

#: The material the 多主题 job is given: every non-readonly source of the two real topics.
MULTI_TOPIC_SOURCES = (
    "原料/检索/系统设计.md",
    "原料/检索/系统设计-副本.md",
    "原料/检索/召回策略.md",
    "原料/检索/召回策略-副本.md",
    "原料/性能/压测数据.md",
    "原料/性能/索引开销.md",
)

#: The material the single-fragment job is given: one note with one paragraph, so the mature note
#: has to keep it. Deleting it would lose the only copy of the thought.
FRAGMENT_SOURCE = "原料/采集/散落的想法.md"

#: The material the 完全重复 job is given: the two duplicate pairs' main notes and copies, so the
#: expected answer is "absorb each copy, then suggest it".
DUPLICATE_SOURCES = (
    "原料/检索/系统设计.md",
    "原料/检索/系统设计-副本.md",
    "原料/检索/召回策略.md",
    "原料/检索/召回策略-副本.md",
)


def files() -> dict[str, str]:
    """The fixture as `{vault-relative path: text}`, the shape `make_vault` wants.

    Read from disk on every call rather than embedded as a dict: the fixture is the source of
    truth, and a case's expected note names have to agree with real files. A case that wants a
    note added for it layers its own `files=` on top of this mapping.
    """
    return {
        path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(ROOT.rglob("*.md"))
    }


def notes() -> list[str]:
    """Every fixture note's vault-relative path, sorted - what `plan_clusters` checks against."""
    return sorted(files())
