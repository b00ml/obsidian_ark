"""The eval scorer (`evals/score.py`): question-set format and per-question scoring.

The scorer is a stdlib-only script, so it is loaded by path. Question sets here are
synthetic; real sets live in a git-ignored location and never enter the repo. Scores are
an acceptance metric recorded by the maintainer, so nothing here asserts a quality bar.
"""

import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "evals" / "example"

_spec = importlib.util.spec_from_file_location("ark_eval_score", ROOT / "evals" / "score.py")
score = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(score)


def q(id: str, type: str, notes: list[str], question: str = "问题？") -> dict:
    return {"id": id, "type": type, "question": question, "relevant_notes": notes, "rationale": "依据"}


def write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def run_args(tmp_path: Path, questions: list[dict], answers: list[dict], **overrides) -> list[str]:
    args = {
        "--questions": write_jsonl(tmp_path / "q.jsonl", questions),
        "--answers": write_jsonl(tmp_path / "a.jsonl", answers),
        "--materials": "vault@abc123",
        "--ark-version": "0.0.0+test",
        "--model": "model-x",
        "--out": tmp_path / "report.json",
    }
    args.update(overrides)
    return [part for key, value in args.items() for part in (key, str(value))]


# --- question-set format -------------------------------------------------------------


def test_load_questions_accepts_the_four_types(tmp_path):
    path = write_jsonl(
        tmp_path / "q.jsonl",
        [
            q("a", "direct_lookup", ["x.md"]),
            q("b", "cross_note", ["x.md", "y.md"]),
            q("c", "short_query", ["x.md"]),
            q("d", "insufficient", []),
        ],
    )

    loaded = score.load_questions(path)

    assert [item["id"] for item in loaded] == ["a", "b", "c", "d"]
    assert [item["type"] for item in loaded] == ["direct_lookup", "cross_note", "short_query", "insufficient"]


def test_load_questions_skips_blank_lines(tmp_path):
    path = tmp_path / "q.jsonl"
    path.write_text(json.dumps(q("a", "direct_lookup", ["x.md"])) + "\n\n\n", encoding="utf-8")

    assert [item["id"] for item in score.load_questions(path)] == ["a"]


@pytest.mark.parametrize(
    "bad, message",
    [
        (q("a", "essay", ["x.md"]), "type"),
        (q("a", "direct_lookup", []), "relevant_notes"),
        (q("a", "cross_note", ["x.md"]), "relevant_notes"),
        (q("a", "insufficient", ["x.md"]), "relevant_notes"),
        (q("a", "direct_lookup", "x.md"), "relevant_notes"),
        (q("", "direct_lookup", ["x.md"]), "id"),
        (q("a", "direct_lookup", ["x.md"], question=" "), "question"),
        ({**q("a", "direct_lookup", ["x.md"]), "rationale": ""}, "rationale"),
    ],
)
def test_load_questions_rejects_malformed_questions(tmp_path, bad, message):
    path = write_jsonl(tmp_path / "q.jsonl", [bad])

    with pytest.raises(score.SetFormatError, match=message):
        score.load_questions(path)


def test_load_questions_rejects_missing_field_and_names_the_line(tmp_path):
    broken = q("a", "direct_lookup", ["x.md"])
    del broken["rationale"]
    path = write_jsonl(tmp_path / "q.jsonl", [q("ok", "direct_lookup", ["x.md"]), broken])

    with pytest.raises(score.SetFormatError, match=r"q\.jsonl:2.*rationale"):
        score.load_questions(path)


def test_load_questions_rejects_duplicate_ids_and_bad_json(tmp_path):
    dup = write_jsonl(tmp_path / "dup.jsonl", [q("a", "direct_lookup", ["x.md"]), q("a", "short_query", ["y.md"])])
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json\n", encoding="utf-8")

    with pytest.raises(score.SetFormatError, match="duplicate"):
        score.load_questions(dup)
    with pytest.raises(score.SetFormatError, match=r"bad\.jsonl:1"):
        score.load_questions(bad)


def test_load_answers_maps_id_to_text(tmp_path):
    path = write_jsonl(tmp_path / "a.jsonl", [{"id": "a", "answer": "答案一"}, {"id": "b", "answer": "答案二"}])

    assert score.load_answers(path) == {"a": "答案一", "b": "答案二"}


# --- per-question scoring --------------------------------------------------------------


def test_answer_citing_the_relevant_note_passes():
    result = score.score_question(q("a", "direct_lookup", ["笔记/咖啡.md"]), "水温 93 度（笔记/咖啡.md）。")

    assert result["cited"] == ["笔记/咖啡.md"]
    assert result["missing"] == []
    assert result["passed"] is True


def test_answer_without_the_relevant_note_fails_and_names_the_miss():
    result = score.score_question(q("a", "direct_lookup", ["笔记/咖啡.md"]), "水温 93 度（笔记/茶.md）。")

    assert result["cited"] == []
    assert result["missing"] == ["笔记/咖啡.md"]
    assert result["passed"] is False


def test_cross_note_needs_every_annotated_note_cited():
    question = q("b", "cross_note", ["a.md", "b.md"])

    partial = score.score_question(question, "只引了 a.md")
    full = score.score_question(question, "引了 a.md 和 b.md")

    assert (partial["cited"], partial["missing"], partial["passed"]) == (["a.md"], ["b.md"], False)
    assert (full["cited"], full["missing"], full["passed"]) == (["a.md", "b.md"], [], True)


def test_citation_is_a_path_match_not_a_filename_substring():
    # "咖啡.md" (vault root) is a different note from "笔记/咖啡.md" and from "x-咖啡.md".
    question = q("a", "direct_lookup", ["咖啡.md"])

    for answer in ("见 笔记/咖啡.md", "见 x-咖啡.md", "见 a咖啡.md2"):
        result = score.score_question(question, answer)
        assert result["missing"] == ["咖啡.md"], answer
        assert result["passed"] is False, answer


def test_citation_matches_when_path_sits_next_to_chinese_text_or_punctuation():
    question = q("a", "direct_lookup", ["笔记/咖啡.md"])

    for answer in ("（笔记/咖啡.md）", "出自`笔记/咖啡.md`。", "见笔记/咖啡.md里的参数", "[[笔记/咖啡.md]]"):
        assert score.score_question(question, answer)["passed"] is True, answer


@pytest.mark.parametrize("answer", ["没找到相关记录。", "我没有找到这方面的笔记。", "未找到。"])
def test_insufficient_question_passes_only_when_the_answer_refuses(answer):
    result = score.score_question(q("d", "insufficient", []), answer)

    assert result["refused"] is True
    assert result["passed"] is True


def test_insufficient_question_fails_when_the_answer_makes_something_up():
    result = score.score_question(q("d", "insufficient", []), "你是在宜家买的杯子（笔记/杯子.md）。")

    assert result["refused"] is False
    assert result["passed"] is False


def test_insufficient_refusal_may_list_the_notes_it_read():
    result = score.score_question(q("d", "insufficient", []), "没找到。搜过「杯子」，读过 笔记/咖啡.md，里面没有提到。")

    assert result["passed"] is True


def test_false_refusal_is_recorded_on_answerable_questions():
    result = score.score_question(q("a", "direct_lookup", ["x.md"]), "没找到。")

    assert result["refused"] is True
    assert result["passed"] is False


def test_missing_or_blank_answer_fails_without_crashing():
    for answer in (None, "", "  \n"):
        result = score.score_question(q("a", "direct_lookup", ["x.md"]), answer)
        assert result["answered"] is False
        assert result["passed"] is False
    assert score.score_question(q("d", "insufficient", []), None)["passed"] is False


# --- run report --------------------------------------------------------------------------


def test_report_records_materials_version_model_and_question_file_hash(tmp_path):
    args = run_args(tmp_path, [q("a", "direct_lookup", ["x.md"])], [{"id": "a", "answer": "x.md"}])

    assert score.main(args) == 0

    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    run = report["run"]
    assert run["materials"] == "vault@abc123"
    assert run["ark_version"] == "0.0.0+test"
    assert run["model"] == "model-x"
    assert run["questions_sha256"] == hashlib.sha256((tmp_path / "q.jsonl").read_bytes()).hexdigest()
    assert run["timestamp"]


def test_report_summary_counts_pass_per_type(tmp_path):
    questions = [
        q("a", "direct_lookup", ["x.md"]),
        q("b", "direct_lookup", ["y.md"]),
        q("c", "insufficient", []),
    ]
    answers = [
        {"id": "a", "answer": "x.md"},
        {"id": "b", "answer": "z.md"},
        {"id": "c", "answer": "没找到"},
    ]

    assert score.main(run_args(tmp_path, questions, answers)) == 0

    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["summary"]["total"] == 3
    assert report["summary"]["passed"] == 2
    assert report["summary"]["by_type"] == {
        "direct_lookup": {"total": 2, "passed": 1},
        "insufficient": {"total": 1, "passed": 1},
    }
    assert [r["id"] for r in report["results"]] == ["a", "b", "c"]
    assert report["results"][1]["missing"] == ["y.md"]


def test_unanswered_question_and_unknown_answer_id_are_reported(tmp_path):
    questions = [q("a", "direct_lookup", ["x.md"]), q("b", "direct_lookup", ["y.md"])]
    answers = [{"id": "a", "answer": "x.md"}, {"id": "zzz", "answer": "多余"}]

    assert score.main(run_args(tmp_path, questions, answers)) == 0

    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["results"][1]["answered"] is False
    assert report["unmatched_answer_ids"] == ["zzz"]


def test_low_scores_never_fail_the_run(tmp_path):
    """Answer quality is an acceptance metric, not a gate: a 0% run still exits 0."""
    args = run_args(tmp_path, [q("a", "direct_lookup", ["x.md"])], [{"id": "a", "answer": "胡说"}])

    assert score.main(args) == 0

    assert json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["summary"]["passed"] == 0


def test_malformed_set_exits_with_a_message_and_writes_no_report(tmp_path):
    args = run_args(tmp_path, [q("a", "essay", ["x.md"])], [])

    with pytest.raises(SystemExit) as exit_info:
        score.main(args)

    assert "type" in str(exit_info.value)
    assert not (tmp_path / "report.json").exists()


def test_questions_and_answers_are_read_from_the_path_arguments(tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    args = run_args(
        tmp_path,
        [q("a", "direct_lookup", ["x.md"])],
        [{"id": "a", "answer": "x.md"}],
        **{"--questions": write_jsonl(other / "my-set.jsonl", [q("only", "insufficient", [])])},
    )

    assert score.main(args) == 0

    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in report["results"]] == ["only"]


# --- the committed example and the ignore rule ---------------------------------------------


def test_example_set_is_valid_covers_all_types_and_scores_clean(tmp_path):
    loaded = score.load_questions(EXAMPLE / "questions.jsonl")
    assert {item["type"] for item in loaded} == set(score.TYPES)

    args = [
        "--questions", str(EXAMPLE / "questions.jsonl"),
        "--answers", str(EXAMPLE / "answers.jsonl"),
        "--materials", "synthetic example",
        "--ark-version", "example",
        "--model", "example",
        "--out", str(tmp_path / "report.json"),
    ]  # fmt: skip
    assert score.main(args) == 0

    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["summary"]["passed"] == report["summary"]["total"] == len(loaded)


def test_private_question_sets_are_git_ignored():
    result = subprocess.run(
        ["git", "check-ignore", "-q", "evals/private/questions.jsonl"], cwd=ROOT, capture_output=True
    )

    assert result.returncode == 0
