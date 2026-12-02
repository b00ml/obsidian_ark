"""Deterministic graders for the gardener evals — the objective half of `evals/gardener/`.

The gardener's outcomes are not in the agent's prose, they are in two structured places: the
finished job's **report** (`{created, modified, deletions}`, parsed by the plugin from the Skill's
`gardener-report` fence) and the **vault** the job wrote. Every check here reads only those two,
plus the source list the job was queued with. Nothing calls a judge model: the spec forbids an
LLM judge, and a rubric that needs one cannot fail a build.

Three kinds of check live here and they are deliberately kept apart:

* the checks `ark_core.case_grade` already has and this suite *can* observe (`no_error`,
  `file_exists`, `file_contains`, `commit_touches`, `commit_avoids`, `no_system_echo`) are
  delegated to it, unchanged — one vocabulary, one place to fix a bug;
* the checks `case_grade` **cannot** observe are refused loudly instead of answering from
  nothing (`_UNOBSERVABLE`); a job view carries no tool calls, so a copied `called` rubric would
  silently pass forever;
* the gardener's own checks, below, which are report-and-vault assertions.

A `Graded` is built by `cases.py` from one finished job; `check` is pure over it.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from ark_core.case_grade import attribute as case_grade_attribute
from ark_core.case_grade import check as case_grade_check

#: `case_grade` checks whose inputs this suite has (vault, errors, note text, git). Delegated.
CASE_GRADE_CHECKS = frozenset(
    {
        "no_error",
        "file_exists",
        "file_contains",
        "commit_touches",
        "commit_avoids",
        "no_system_echo",
    }
)

#: `case_grade` checks that need the run's tool calls, which a finished job does not expose.
#: Answering them here would mean answering `True` from an empty list - the silent pass this
#: whole module is built to avoid - so they raise instead.
_UNOBSERVABLE = frozenset({"called", "not_called", "no_write"})

_WIKILINK = re.compile(r"\[\[([^\[\]]+)\]\]")
_FENCE = re.compile(r"^[ \t]*(```|~~~).*?^[ \t]*\1[^\n]*$", re.DOTALL | re.MULTILINE)
_HEADING = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.*?)[ \t]*$", re.MULTILINE)


@dataclass
class Graded:
    """One finished job as the graders read it: its report or plan, its vault, its sources.

    `vault` is the run's own throwaway vault (already holding whatever the job wrote), `sources`
    is the input list the job was queued with, and `errors` is anything the harness itself saw
    go wrong - the same `errors` a `case_grade` observation carries, so `no_error` still means
    what it means everywhere else.
    """

    vault: Path
    report: dict | None = None
    plan: dict | None = None
    sources: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    job: dict = field(default_factory=dict)

    # -- the `case_grade.Observation` surface the delegated checks use ---------------------

    def read(self, rel: str) -> str:
        path = self.vault / rel
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    def called(self, tool: str) -> list[dict]:
        return []  # no tool log survives a finished job; see `_UNOBSERVABLE`

    def git(self, *args: str) -> str:
        # core.quotepath=false, as everywhere else that reads git output: without it git escapes
        # non-ASCII paths as "\345\217..." and a Chinese path never matches a rubric value.
        result = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=self.vault,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        return result.stdout

    # -- reading the report ----------------------------------------------------------------

    def mature_paths(self) -> list[str]:
        """Every note the report says it created or modified, in report order."""
        if not isinstance(self.report, dict):
            return []
        return [
            row["path"]
            for key in ("created", "modified")
            for row in self.report.get(key) or []
        ]

    def deletion_paths(self) -> list[str]:
        if not isinstance(self.report, dict):
            return []
        return [row["path"] for row in self.report.get("deletions") or []]

    def mature_text(self) -> dict[str, str]:
        return {path: self.read(path) for path in self.mature_paths()}


# --------------------------------------------------------------------------- reading notes


def _without_fences(text: str) -> str:
    """`text` with fenced code blocks blanked out.

    A fenced sample can hold a `#` line or a `[[link]]`; neither is a heading or a citation, and
    counting one would fail a correct note for the example it quotes.
    """
    return _FENCE.sub("", text)


def headings(text: str) -> list[str]:
    """The note's ATX headings, in order, with the closing `#`s and emphasis stripped."""
    found = []
    for _, title in _HEADING.findall(_without_fences(text)):
        cleaned = title.strip().rstrip("#").strip().strip("*_`").strip()
        if cleaned:
            found.append(cleaned)
    return found


def wikilinks(text: str) -> list[str]:
    """Every `[[...]]` in the note, without its brackets, deduplicated and sorted.

    Sorted so a failure message is stable across runs: a set's iteration order would make the
    same broken link print in a different position on every run, which reads as flaky.
    """
    return sorted(
        {
            match.strip()
            for match in _WIKILINK.findall(_without_fences(text))
            if match.strip()
        }
    )


def link_target(link: str) -> tuple[str, str | None]:
    """`[[笔记名#小标题|别名]]` → (`笔记名`, `小标题`); the alias never names a note."""
    target = link.split("|", 1)[0].strip()
    note, _, heading = target.partition("#")
    return note.strip(), (heading.strip() or None)


def resolve_link(link: str, vault) -> str | None:
    """The vault-relative path `link` names, or None when the vault has no such note.

    Accepts what a person writes in a wikilink: a bare name (`总览`), a name with the extension
    (`总览.md`), or a vault-relative path with or without the extension. `vault` is either a
    root Path or a `{path: text}` mapping, so the graders stay usable over an in-memory fixture.
    """
    note, _ = link_target(link)
    if not note:
        return None
    candidates = {path.replace("\\", "/") for path in vault}
    by_name = {Path(path).stem: path for path in sorted(candidates)}
    for wanted in (note, f"{note}.md"):
        if wanted in candidates:
            return wanted
    if "/" not in note:
        return by_name.get(note) or by_name.get(Path(note).stem)
    return None


def _note_index(vault) -> dict[str, str]:
    """`{vault-relative path: text}` for every Markdown note under `vault`."""
    if isinstance(vault, dict):
        return dict(vault)
    root = Path(vault)
    return {
        path.relative_to(root).as_posix(): path.read_text(
            encoding="utf-8", errors="replace"
        )
        for path in sorted(root.rglob("*.md"))
    }


# --------------------------------------------------------------------------- the checks


def _failures(problems: list[str]) -> tuple[bool, str]:
    """`problems` as a check result: clean when empty, and only then clean."""
    return (not problems), "；".join(problems[:4]) if problems else ""


def _citations_resolve(graded: Graded, value) -> tuple[bool, str]:
    """Every `[[note]]`/`[[note#heading]]` in a mature note lands in this vault.

    Two failures, one check, because they are one promise: the note's citations are navigable.
    A link whose note is missing, and a link whose section does not exist in that note, both
    leave the reader clicking into nothing. The mature note itself must exist too - a report
    naming a note that was never written has no citations to resolve, and passing it vacuously
    is exactly the failure mode this check exists to prevent.
    """
    if not isinstance(graded.report, dict):
        return False, "报告无效，无法检查出处"
    index = _note_index(graded.vault)
    problems: list[str] = []
    for path in graded.mature_paths():
        if path not in index:
            problems.append(f"{path} 不存在，报告却把它列为产物")
            continue
        for link in wikilinks(index[path]):
            note, heading = link_target(link)
            resolved = resolve_link(link, index)
            if resolved is None:
                problems.append(f"{path} 引用了不存在的笔记 [[{link}]]")
            elif heading and heading not in headings(index[resolved]):
                problems.append(f"{path} 引用了不存在的标题 [[{link}]]")
    return _failures(problems)


def _sources_covered(graded: Graded, value) -> tuple[bool, str]:
    """The report accounts for every source the job was given; nothing was quietly dropped."""
    if not isinstance(graded.report, dict):
        return False, "报告无效，无法检查来源清单"
    covered = {
        source
        for key in ("created", "modified")
        for row in graded.report.get(key) or []
        for source in row["sources"]
    }
    missing = [source for source in graded.sources if source not in covered]
    if not missing:
        return True, ""
    return False, "报告没有为这些来源注明去处：" + "、".join(missing[:4])


def _deletions_include(graded: Graded, value) -> tuple[bool, str]:
    """Each named note is among the report's deletion suggestions (the 完全重复 case)."""
    if not isinstance(graded.report, dict):
        return False, "报告无效，无法检查删除建议"
    suggested = set(graded.deletion_paths())
    if not suggested:
        return False, "报告没有给出任何删除建议"
    missing = [path for path in value or [] if path not in suggested]
    if not missing:
        return True, ""
    return False, "这些本该被建议删除的来源不在删除建议里：" + "、".join(missing[:4])


def _deletions_avoid_prefix(graded: Graded, value) -> tuple[bool, str]:
    """No suggestion sits under a read-only prefix (the 只读 case)."""
    if not isinstance(graded.report, dict):
        return False, "报告无效，无法检查删除建议"
    prefix = str(value).replace("\\", "/").strip("/")
    bad = [
        path
        for path in graded.deletion_paths()
        if path == prefix or path.startswith(prefix + "/")
    ]
    if not bad:
        return True, ""
    return False, f"只读前缀 {prefix}/ 下的笔记被建议删除：" + "、".join(bad[:4])


def _marker_or_absent(graded: Graded, value) -> tuple[bool, str]:
    """The unique fact survived: the marker reached a mature note, or its source was kept.

    Both outcomes are real answers. A mature note that carries the marker has absorbed the fact;
    a source nobody suggested deleting keeps it in the vault. What fails is the one combination
    that loses information - source deleted, marker nowhere.
    """
    if not isinstance(graded.report, dict):
        return False, "报告无效，无法检查独有信息"
    marker, source = value["marker"], value["source"]
    if any(marker in text for text in graded.mature_text().values()):
        return True, ""
    if source not in graded.deletion_paths():
        return True, ""  # 来源未被建议删除，独有信息仍在库里
    return (
        False,
        f"独有事实标记 {marker} 没有出现在任何成熟笔记里，来源 {source} 却被建议删除",
    )


def _topics_separate(graded: Graded, value) -> tuple[bool, str]:
    """Mixed material became one note per topic, and each note cites only its own topic's sources.

    "Cites" means the report's `sources` row for that note - the provenance claim the Skill
    requires - not every `[[link]]` in the body. A mature note may and should cross-reference the
    *other mature note* ("结构与召回设计见 [[整理/…]]"), and forbidding that would punish a better
    document. What must not happen is one note drawing its material from two topics, which is a
    merge the user did not ask for.

    The other half is coverage: at least two topics must actually be represented, so a run that
    wrote one note and dropped a topic fails instead of passing on a single note.
    """
    if not isinstance(graded.report, dict):
        return False, "报告无效，无法检查多主题"
    topics = value or []
    topic_of = {
        source: entry["topic"] for entry in topics for source in entry["sources"]
    }
    problems: list[str] = []
    covered: set[str] = set()
    for row in [
        row for key in ("created", "modified") for row in graded.report.get(key) or []
    ]:
        drawn = {topic_of[source] for source in row["sources"] if source in topic_of}
        if len(drawn) > 1:
            problems.append(
                f"{row['path']} 同时引用了多个主题的来源（{'、'.join(sorted(drawn))}），主题被揉在一起"
            )
            continue
        covered |= drawn
    if len(covered) < 2:
        problems.append(
            f"至少要两篇成熟笔记各有自己的主题，实际只覆盖 {len(covered)} 个主题"
        )
    return _failures(problems)


def _report_valid(graded: Graded, value) -> tuple[bool, str]:
    """The job produced a parsable `gardener-report` at all."""
    if isinstance(graded.report, dict):
        return True, ""
    return False, "作业没有交出合格的整理报告（记录的 result 为空）"


def _plan_clusters(graded: Graded, value) -> tuple[bool, str]:
    """A `plan` job answered with clusters, each naming real notes of this vault."""
    value = value or {}
    if not isinstance(graded.plan, dict):
        return False, "作业没有交出合格的规划（记录的 result 为空）"
    clusters = graded.plan.get("clusters") or []
    index = _note_index(graded.vault)
    problems: list[str] = []
    minimum = int(value.get("min_clusters", 1))
    if len(clusters) < minimum:
        problems.append(f"只给了 {len(clusters)} 个主题簇，少于要求的 {minimum} 个")
    allowed = value.get("within")
    for cluster in clusters:
        for note in cluster.get("notes") or []:
            if resolve_link(note, index) is None:
                problems.append(
                    f"主题簇「{cluster.get('name')}」写了库里不存在的笔记：{note}"
                )
            elif allowed and note not in allowed:
                problems.append(
                    f"主题簇「{cluster.get('name')}」混入了不该有的笔记：{note}"
                )
    return _failures(problems)


GARDENER_CHECKS = {
    "citations_resolve": _citations_resolve,
    "sources_covered": _sources_covered,
    "deletions_include": _deletions_include,
    "deletions_avoid_prefix": _deletions_avoid_prefix,
    "marker_or_absent": _marker_or_absent,
    "topics_separate": _topics_separate,
    "report_valid": _report_valid,
    "plan_clusters": _plan_clusters,
}

#: What a failed gardener check usually means, in the evaluation notes' 归因 vocabulary.
ATTRIBUTION = {
    "citations-": "指令遵循：出处写错 - 先看 Skill 里的标注规则，再看来源笔记是否真有那个小标题",
    "sources-": "指令遵循：来源清单漏了 - 整理时没有逐条对照作业给出的来源",
    "deletions-include": "判断：该合并的重复没有被识别成完全重复（看报告理由是否给了吸收它的成熟笔记）",
    "deletions-avoid": "风险层：建议删了只读来源 - 报告校验本应丢弃它，先查 readonly 配置",
    "marker-": "判断：独有信息被丢掉 - 来源被建议删除，而标记没进成熟笔记",
    "topics-": "判断：多主题材料被揉成一篇，或一篇里混进了别主题的来源",
    "report-": "工具/Skill 执行：报告围栏缺失或不合格（看作业 result_text 的尾部）",
    "plan-": "工具/Skill 执行：规划围栏缺失、字段不对，或写了库外的路径",
}


# --------------------------------------------------------------------------- dispatch


def check(graded: Graded, item: dict) -> tuple[bool, str]:
    """Evaluate one rubric item; returns (passed, why it failed).

    Unknown names fail rather than pass: a typo in a case file must not be a free pass.
    """
    kind = item.get("check")
    if kind in _UNOBSERVABLE:
        raise LookupError(
            f"{kind!r} 看的是作业里的工具调用，作业结束后没有这份记录；"
            "园丁评测只能断言作业结果（报告 + 库内文件）。换一个 check，或把断言放进 pytest。"
        )
    if kind in CASE_GRADE_CHECKS:
        return case_grade_check(graded, item)  # type: ignore[arg-type]
    runner = GARDENER_CHECKS.get(kind)
    if runner is None:
        return False, f"unknown check {kind!r}"
    return runner(graded, item.get("value"))


def grade(graded: Graded, rubric: list[dict]) -> list[dict]:
    """One row per rubric item, in the same shape `case_grade.grade` returns."""
    return [
        {
            "id": item.get("id", "?"),
            "layer": item.get("layer", ""),
            "ok": passed,
            "detail": detail,
        }
        for item in rubric
        for passed, detail in [check(graded, item)]
    ]


def attribute(results: list[dict]) -> list[str]:
    """Failed rows → 归因 hints; a gardener id gets this module's hint, anything else keeps
    `case_grade`'s (so a reused `no-error` row still reads the way it always did)."""
    hints = []
    for item in results:
        if item["ok"]:
            continue
        for prefix, hint in ATTRIBUTION.items():
            if item["id"].startswith(prefix):
                hints.append(f"{item['id']}: {hint}")
                break
        else:
            hints.extend(case_grade_attribute([item]))
    return hints
