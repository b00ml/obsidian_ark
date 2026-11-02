"""Score already-produced answers against a question set and record the run.

    python evals/score.py --questions SET.jsonl --answers ANSWERS.jsonl \
        --materials "..." --ark-version "..." --model "..." --out report.json

The script never calls an LLM or Ark. It checks answers a host has already produced.
Scores are an acceptance metric recorded by the maintainer; the exit code is 0 whatever
the scores are, and nothing in the test suite gates on them.

Question set: JSONL, one object per line.
    id              unique string
    type            direct_lookup | cross_note | short_query | insufficient
    question        the text put to the host
    relevant_notes  vault-relative paths the answer should cite; [] exactly for insufficient
    rationale       why those notes answer the question (or why nothing does)
Answers: JSONL, one {"id": ..., "answer": ...} per line.
"""

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

TYPES = ("direct_lookup", "cross_note", "short_query", "insufficient")

# What a "没找到" answer looks like; the ask Skill tells hosts to say so plainly.
_REFUSAL = re.compile(r"没找到|没有找到|未找到|找不到|没查到|没有查到|资料不足")


class SetFormatError(ValueError):
    """A question or answer file does not follow the documented format."""


def _read_jsonl(path: Path) -> list[tuple[int, dict]]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as e:
            raise SetFormatError(f"{path.name}:{number}: not valid JSON ({e.msg})") from None
        if not isinstance(row, dict):
            raise SetFormatError(f"{path.name}:{number}: each line must be a JSON object")
        rows.append((number, row))
    return rows


def _text_field(row: dict, field: str, where: str) -> str:
    if field not in row:
        raise SetFormatError(f"{where}: missing field '{field}'")
    value = row[field]
    if not isinstance(value, str) or not value.strip():
        raise SetFormatError(f"{where}: {field} must be a non-empty string")
    return value


def _check_question(row: dict, where: str) -> None:
    _text_field(row, "id", where)
    _text_field(row, "question", where)
    _text_field(row, "rationale", where)
    kind = _text_field(row, "type", where)
    if kind not in TYPES:
        raise SetFormatError(f"{where}: type must be one of {', '.join(TYPES)}")
    notes = row.get("relevant_notes")
    if not isinstance(notes, list) or not all(isinstance(n, str) and n.strip() for n in notes):
        raise SetFormatError(f"{where}: relevant_notes must be a list of note paths")
    if kind == "insufficient" and notes:
        raise SetFormatError(f"{where}: relevant_notes must be empty for insufficient questions")
    if kind != "insufficient" and not notes:
        raise SetFormatError(f"{where}: relevant_notes must name at least one note for {kind}")
    if kind == "cross_note" and len(notes) < 2:
        raise SetFormatError(f"{where}: relevant_notes must name at least two notes for cross_note")


def load_questions(path: Path) -> list[dict]:
    questions, seen = [], set()
    for number, row in _read_jsonl(path):
        where = f"{path.name}:{number}"
        _check_question(row, where)
        if row["id"] in seen:
            raise SetFormatError(f"{where}: duplicate id '{row['id']}'")
        seen.add(row["id"])
        questions.append(row)
    return questions


def load_answers(path: Path) -> dict[str, str]:
    answers: dict[str, str] = {}
    for number, row in _read_jsonl(path):
        where = f"{path.name}:{number}"
        key = _text_field(row, "id", where)
        if not isinstance(row.get("answer"), str):
            raise SetFormatError(f"{where}: answer must be a string")
        if key in answers:
            raise SetFormatError(f"{where}: duplicate id '{key}'")
        answers[key] = row["answer"]
    return answers


def _cites(answer: str, note: str) -> bool:
    """True if `note` appears as a whole path: not the tail of a longer path or name."""
    pattern = r"(?<![A-Za-z0-9_\-./\\])" + re.escape(note) + r"(?![A-Za-z0-9_])"
    return re.search(pattern, answer) is not None


def score_question(question: dict, answer: str | None) -> dict:
    """Per-question record: which annotated notes the answer cited, and whether it refused.

    `passed` means: every annotated note is cited (answerable types), or the answer
    refuses (insufficient). A missing or blank answer never passes.
    """
    answered = bool(answer and answer.strip())
    text = answer if answered else ""
    expected = question["relevant_notes"]
    cited = [n for n in expected if _cites(text, n)]
    refused = bool(_REFUSAL.search(text))
    if question["type"] == "insufficient":
        passed = answered and refused
    else:
        passed = answered and len(cited) == len(expected)
    return {
        "id": question["id"],
        "type": question["type"],
        "answered": answered,
        "expected_notes": expected,
        "cited": cited,
        "missing": [n for n in expected if n not in cited],
        "refused": refused,
        "passed": passed,
    }


def _summary(results: list[dict]) -> dict:
    by_type: dict[str, dict] = {}
    for r in results:
        entry = by_type.setdefault(r["type"], {"total": 0, "passed": 0})
        entry["total"] += 1
        entry["passed"] += r["passed"]
    return {
        "total": len(results),
        "passed": sum(r["passed"] for r in results),
        "by_type": by_type,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--questions", type=Path, required=True, help="question set (JSONL)")
    parser.add_argument("--answers", type=Path, required=True, help="answers to score (JSONL)")
    parser.add_argument("--materials", required=True, help="what the host answered from, e.g. vault commit")
    parser.add_argument("--ark-version", required=True, help="Ark version or commit under test")
    parser.add_argument("--model", required=True, help="model the host ran")
    parser.add_argument("--out", type=Path, required=True, help="where to write the JSON report")
    args = parser.parse_args(argv)

    try:
        questions = load_questions(args.questions)
        answers = load_answers(args.answers)
    except (SetFormatError, OSError) as e:
        sys.exit(f"score: {e}")

    results = [score_question(q, answers.get(q["id"])) for q in questions]
    report = {
        "run": {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "materials": args.materials,
            "ark_version": args.ark_version,
            "model": args.model,
            "questions_sha256": hashlib.sha256(args.questions.read_bytes()).hexdigest(),
        },
        "summary": _summary(results),
        "results": results,
        "unmatched_answer_ids": sorted(set(answers) - {q["id"] for q in questions}),
    }
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    summary = report["summary"]
    print(f"{summary['passed']}/{summary['total']} passed -> {args.out}")
    for r in results:
        if r["passed"]:
            continue
        reason = "did not refuse" if r["type"] == "insufficient" else f"missing {r['missing']}"
        print(f"  {r['id']} ({r['type']}): {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
