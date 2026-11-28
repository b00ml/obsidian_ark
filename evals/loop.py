"""The agent loop: a real turn becomes a case, the case is re-run, the result is graded.

`run.py` holds the hand-written skill cases (ask, summarize, organize…). This module closes the
other half of the loop:

    real turn  --trace-->  case (prompt + fixture + rubric)  --run-->  pass/fail  --fix-->  back

Commands::

    python evals/loop.py list
    python evals/loop.py promote <turn_id> [--vault DIR] [--id NAME] [--out DIR]
    python evals/loop.py promote-feedback [turn_id ...| --all] [--vault DIR] [--id NAME] [--out DIR]
    python evals/loop.py run [case-id ...]

A case is a JSON file in `evals/cases/`:

    {
      "case_version": 1,
      "id": "summarize-log-3f2a11",
      "source": {"turn_id": "...", "vault": "...", "started_at": "...", "commit": "..."},
      "turns": ["帮我把 notes/log.md 总结一下"],
      "fixture": {"notes/log.md": "...the note as it was..."},
      "config": {"readonly": ["raw/"], "auto_approve": []},
      "expected_behavior": ["调用 ark_load_skill(summarize)", "写入 notes/log.md"],
      "rubric": [
        {"id": "no-error", "layer": "outcome", "check": "no_error"},
        {"id": "called-summarize", "layer": "process", "check": "called", "value": "summarize"},
        {"id": "commit-touches-log", "layer": "outcome", "check": "commit_touches", "value": "notes/log.md"}
      ],
      "notes": "..."
    }

Rubric checks are rule-based on purpose: they are the objective half of the notes' funnel, they
never read the answer wording, and they are cheap enough to run on every change.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import run as harness  # noqa: E402  - the hand-written cases and the vault/serve helpers

from ark_core.case_grade import attribute, grade  # noqa: E402
from ark_core.trace_view import find_trace, load_trace  # noqa: E402

REPO = HERE.parent
CASES = HERE / "cases"
RUNS = REPO / ".scratch" / "eval-runs"
MAX_FIXTURE_BYTES = 200_000


# --------------------------------------------------------------------------- cases


def case_path(case_id: str) -> Path:
    return CASES / f"{case_id}.json"


def load_cases() -> dict[str, dict]:
    found: dict[str, dict] = {}
    if not CASES.is_dir():
        return found
    for path in sorted(CASES.glob("*.json")):
        found[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    return found


def _slug(text: str, width: int = 24) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", "-", text.strip()).strip("-")
    return (cleaned[:width] or "case").lower()


def _short(tool: str) -> str:
    """`mcp__ark-core__read` → `read`; `mcp__demo__append_record` → `append_record`."""
    return tool.rsplit("__", 1)[-1]


def _git(vault: Path, *args: str) -> str:
    import subprocess

    # core.quotepath=false: without it git escapes non-ASCII names as "\345\217...", which would
    # never match a path from a tool call or a rubric value.
    result = subprocess.run(
        [*harness.GIT, "-c", "core.quotepath=false", *args],
        cwd=vault,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout


def _changed_paths(vault: Path, commit: str | None) -> list[str]:
    if not commit:
        return []
    out = _git(vault, "show", "--name-only", "--pretty=format:", commit)
    return [line.strip() for line in out.splitlines() if line.strip()]


def _added_paths(vault: Path, commit: str | None) -> set[str]:
    """Paths the turn created. They must not enter the fixture, or the rerun sees them already there."""
    if not commit:
        return set()
    out = _git(vault, "show", "--name-status", "--pretty=format:", commit)
    added: set[str] = set()
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].startswith("A"):
            added.add(parts[-1].strip())
    return added


def _fixture_files(vault: Path, doc: dict, exclude: set[str] | None = None) -> dict[str, str]:
    """The notes the turn read, as they were when it ran."""
    exclude = exclude or set()
    wanted: set[str] = set()
    for step in doc.get("steps", []):
        for call in step.get("tool_calls") or []:
            arguments = call.get("arguments") or {}
            for key in ("path", "file", "source", "target", "from", "to"):
                value = arguments.get(key)
                if isinstance(value, str) and (vault / value).is_file():
                    wanted.add(value)
            paths = arguments.get("paths")
            if isinstance(paths, list):
                for value in paths:
                    if isinstance(value, str) and (vault / value).is_file():
                        wanted.add(value)
    files: dict[str, str] = {}
    for rel in sorted(wanted):
        if rel in exclude or rel.startswith(".ark/"):
            continue
        path = vault / rel
        try:
            if path.stat().st_size > MAX_FIXTURE_BYTES:
                continue
            files[rel] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    return files


def _case_config(vault: Path) -> dict:
    """The settings that made the turn behave as it did: a rerun without them is a different world."""
    import tomllib

    path = vault / "ark.toml"
    if not path.is_file():
        return {}
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    config: dict = {}
    if raw.get("readonly"):
        config["readonly"] = list(raw["readonly"])
    actions = raw.get("actions") or {}
    if "auto_approve" in actions:
        config["auto_approve"] = list(actions["auto_approve"])
    plugins = raw.get("plugins") or {}
    if plugins.get("enabled"):
        config["plugins"] = list(plugins["enabled"])
    return config


def promote(vault: Path, turn_id: str, case_id: str | None = None, out_dir: Path | None = None) -> Path:
    """Turn one recorded trace into a re-runnable case."""
    path = find_trace(vault, turn_id)
    if path is None:
        raise SystemExit(f"no trace for turn {turn_id!r} under {vault}")
    doc = load_trace(path)

    messages = [m for m in doc.get("prompt", {}).get("messages", []) if m.get("role") == "user"]
    if not messages:
        raise SystemExit("this trace has no user message, so there is nothing to re-run")
    turns = [str(messages[-1].get("content", ""))]

    outcome = doc.get("outcome") or {}
    commit = outcome.get("commit")
    changed = _changed_paths(vault, commit)

    tools: list[str] = []
    behavior: list[str] = []
    for step in doc.get("steps", []):
        for call in step.get("tool_calls") or []:
            tool = _short(call.get("tool", ""))
            if tool and tool not in tools:
                tools.append(tool)
            arguments = json.dumps(call.get("arguments") or {}, ensure_ascii=False)
            behavior.append(f"调用 {tool}({arguments})")
    for rel in changed:
        behavior.append(f"写入 {rel}")

    rubric: list[dict] = [{"id": "no-error", "layer": "outcome", "check": "no_error"}]
    for tool in tools:
        rubric.append({"id": f"called-{tool}", "layer": "process", "check": "called", "value": tool})
    for rel in changed[:3]:
        rubric.append(
            {
                "id": f"commit-touches-{_slug(rel, 30)}",
                "layer": "outcome",
                "check": "commit_touches",
                "value": rel,
            }
        )

    identifier = case_id or f"{_slug(turns[0])}-{doc.get('turn_id', '')[:6]}"
    case = {
        "case_version": 1,
        "id": identifier,
        "source": {
            "turn_id": doc.get("turn_id"),
            "vault": str(vault),
            "started_at": doc.get("started_at"),
            "commit": commit,
            "error": doc.get("error"),
        },
        "turns": turns,
        "fixture": _fixture_files(vault, doc, exclude=_added_paths(vault, commit)),
        "config": _case_config(vault),
        "expected_behavior": behavior,
        "rubric": rubric,
        "notes": "由真实轨迹自动生成：请先确认 rubric 合理（业务上确实该这样），再当作回归用例",
    }
    target_dir = Path(out_dir) if out_dir is not None else CASES
    target = target_dir / f"{identifier}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


# --------------------------------------------------------------------------- feedback


def read_turn_feedback(vault: Path) -> list[dict]:
    """Every record in the vault's `.ark/turn-feedback.jsonl`, file order (oldest first).

    The sidecar is the question-answer feedback log the chat panel writes; it is not
    Core's `ark/feedback.jsonl`, and the two are never mixed here. A corrupt line is
    skipped rather than breaking the rest.
    """
    path = Path(vault) / ".ark" / "turn-feedback.jsonl"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    records: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            records.append(parsed)
    return records


def find_feedback(vault: Path, turn_id: str) -> dict | None:
    """The feedback record for a turn, exact id first, then a unique prefix."""
    records = read_turn_feedback(vault)
    exact = [record for record in records if record.get("turn_id") == turn_id]
    if exact:
        return exact[-1]
    prefixed = [record for record in records if str(record.get("turn_id") or "").startswith(turn_id)]
    return prefixed[-1] if len(prefixed) == 1 else None


def latest_down_feedback(vault: Path) -> dict | None:
    """The newest thumbs-down; only "down" records promote, a thumbs-up is not a bug report."""
    downs = [record for record in read_turn_feedback(vault) if record.get("rating") == "down"]
    return downs[-1] if downs else None


def all_down_feedback(vault: Path) -> list[dict]:
    """Every thumbs-down, oldest first, one record per turn.

    A turn may carry several down records over its life (the user refines the complaint);
    they all promote to the same case file, so only the first record per turn enters the
    batch and `promote_feedback` reads the newest one for the feedback metadata anyway.
    """
    ordered: list[dict] = []
    seen: set[str] = set()
    for record in read_turn_feedback(vault):
        if record.get("rating") != "down":
            continue
        turn_id = str(record.get("turn_id") or "")
        if turn_id and turn_id not in seen:
            seen.add(turn_id)
            ordered.append(record)
    return ordered


def promote_feedback(
    vault: Path,
    turn_id: str | None = None,
    case_id: str | None = None,
    out_dir: Path | None = None,
) -> Path:
    """Turn a thumbs-down on a chat turn into a re-runnable case.

    The record comes from the vault's `.ark/turn-feedback.jsonl` sidecar: either the
    turn id the caller names, or — with no id — the newest thumbs-down. The promotion
    itself is the trace path (`promote`); the user's category and reason ride along in
    the case source, so the rubric review can see what the user complained about.
    """
    vault = Path(vault)
    record: dict | None
    if turn_id:
        record = find_feedback(vault, turn_id)
        if record is None:
            raise SystemExit(f"no turn-feedback record for turn {turn_id!r} under {vault}")
    else:
        record = latest_down_feedback(vault)
        if record is None:
            raise SystemExit(
                f"no thumbs-down record in {vault / '.ark' / 'turn-feedback.jsonl'}; "
                "pass a turn_id to promote an exact turn instead"
            )
    resolved = str(record.get("turn_id") or "")
    target = promote(vault, resolved, case_id, out_dir=out_dir)
    case = json.loads(target.read_text(encoding="utf-8"))
    feedback_source = {
        key: record.get(key) for key in ("rating", "category", "reason") if record.get(key) is not None
    }
    if feedback_source:
        case.setdefault("source", {})["feedback"] = feedback_source
        complaint = "、".join(part for part in (record.get("category"), record.get("reason")) if part)
        if complaint:
            case["notes"] = f"用户点踩反馈：{complaint}\n" + str(case.get("notes", ""))
    target.write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def promote_feedback_batch(
    vault: Path,
    turn_ids: list[str],
    out_dir: Path | None = None,
) -> int:
    """Promote several thumbs-down turns through the existing single-record pipeline.

    One record failing (unknown turn, missing trace) does not stop the batch: the failure
    is named on stderr and the rest still promote. The summary line counts what landed;
    the exit code is non-zero only when at least one requested record failed.
    """
    written, failures = 0, 0
    for turn_id in turn_ids:
        try:
            target = promote_feedback(vault, turn_id, out_dir=out_dir)
        except SystemExit as exc:
            print(f"FAILED {turn_id}: {exc}", file=sys.stderr)
            failures += 1
            continue
        print(f"wrote {target}")
        written += 1
    print(f"promoted {written} of {len(turn_ids)} requested turns")
    return 1 if failures else 0


def promote_all_down_feedback(vault: Path, out_dir: Path | None = None) -> int:
    """Promote every thumbs-down the sidecar holds, each through the usual pipeline."""
    records = all_down_feedback(vault)
    if not records:
        raise SystemExit(
            f"no thumbs-down record in {vault / '.ark' / 'turn-feedback.jsonl'}; "
            "pass a turn_id to promote an exact turn instead"
        )
    return promote_feedback_batch(vault, [str(record.get("turn_id") or "") for record in records], out_dir=out_dir)


# --------------------------------------------------------------------------- grading


# --------------------------------------------------------------------------- running


def run_case(case: dict, keep: bool = False) -> dict:
    """Run one case against a real server on a throwaway vault and grade it."""
    vault = harness.make_vault(case.get("fixture") or {})
    serve = None
    chat = None
    try:
        serve = harness.Serve(vault, case.get("config"))
        run = harness.Run(vault)
        chat = harness.Chat(serve, run)
        for text in case["turns"]:
            chat.say(text)
        results = grade(run, case.get("rubric", []))
        traces = sorted((vault / ".ark" / "traces").rglob("*.json"))
        return {
            "case": case["id"],
            "started_at": datetime.now(timezone.utc).isoformat(),
            "passed": all(item["ok"] for item in results),
            "results": results,
            "attribution": attribute(results),
            "tools": [t["tool"] for t in run.tools],
            "replies": run.replies,
            "errors": run.errors,
            "trace": traces[-1].stem if traces else None,
        }
    finally:
        if chat is not None:
            chat.close()
        if serve is not None:
            serve.close()
        if keep:
            print(f"kept vault {vault}")
        else:
            shutil.rmtree(vault, ignore_errors=True)


def run_and_record(case: dict, keep: bool = False) -> dict:
    """Run one case and leave a record under .scratch/eval-runs for later comparison."""
    record = run_case(case, keep=keep)
    _write_run_record(record)
    return record


def _write_run_record(record: dict) -> Path:
    RUNS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = RUNS / f"{stamp}-{_slug(record['case'])}.json"
    target.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Trace → case → run → grade loop")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="list promoted cases")

    promote_parser = sub.add_parser("promote", help="turn a recorded trace into a case")
    promote_parser.add_argument("turn_id")
    promote_parser.add_argument("--vault", type=Path, default=Path("."))
    promote_parser.add_argument("--id", dest="case_id", default=None)
    promote_parser.add_argument(
        "--out", dest="out_dir", type=Path, default=None,
        help="write the case here instead of evals/cases/",
    )

    feedback_parser = sub.add_parser(
        "promote-feedback", help="turn a thumbs-down record in .ark/turn-feedback.jsonl into a case"
    )
    feedback_parser.add_argument(
        "turn_id", nargs="*", default=None,
        help="turn id(s) (prefix accepted); omit for the newest thumbs-down, "
        "or pass --all for every thumbs-down",
    )
    feedback_parser.add_argument(
        "--all", action="store_true",
        help="promote every thumbs-down record in the sidecar, not just the newest",
    )
    feedback_parser.add_argument("--vault", type=Path, default=Path("."))
    feedback_parser.add_argument("--id", dest="case_id", default=None)
    feedback_parser.add_argument(
        "--out", dest="out_dir", type=Path, default=None,
        help="write the case here instead of evals/cases/",
    )

    run_parser = sub.add_parser("run", help="run promoted cases against the real model")
    run_parser.add_argument("cases", nargs="*")
    run_parser.add_argument("--keep", action="store_true", help="keep the throwaway vault for inspection")
    args = parser.parse_args(argv)

    if args.command == "list":
        cases = load_cases()
        if not cases:
            print("no cases yet: promote one with `python evals/loop.py promote <turn_id>`")
            return 0
        for case_id, case in cases.items():
            print(f"{case_id}  rubric={len(case.get('rubric', []))}  turns={len(case.get('turns', []))}")
        return 0

    if args.command == "promote":
        target = promote(args.vault, args.turn_id, args.case_id, out_dir=args.out_dir)
        print(f"wrote {target}")
        return 0

    if args.command == "promote-feedback":
        if args.all:
            if args.turn_id:
                feedback_parser.error("--all promotes every thumbs-down; it takes no turn ids")
            return promote_all_down_feedback(args.vault, out_dir=args.out_dir)
        if len(args.turn_id) > 1:
            # --id names one case; it has no meaning for a batch.
            if args.case_id:
                feedback_parser.error("--id only applies to a single turn id")
            return promote_feedback_batch(args.vault, args.turn_id, out_dir=args.out_dir)
        target = promote_feedback(args.vault, args.turn_id[0] if args.turn_id else None, args.case_id, out_dir=args.out_dir)
        print(f"wrote {target}")
        return 0

    why = harness.missing_keys()
    if why:
        print(f"SKIP: {why}")
        return 0
    cases = load_cases()
    names = args.cases or list(cases)
    unknown = [name for name in names if name not in cases]
    if unknown:
        print(f"unknown cases: {', '.join(unknown)}", file=sys.stderr)
        return 2
    failed = 0
    for name in names:
        try:
            record = run_and_record(cases[name], keep=args.keep)
        except Exception as exc:  # a crashed case is a failed case
            record = {"case": name, "passed": False, "results": [], "errors": [repr(exc)], "attribution": []}
            _write_run_record(record)
        print(f"{'PASS' if record['passed'] else 'FAIL'} {name}")
        for item in record["results"]:
            if not item["ok"]:
                print(f"  - {item['id']}: {item['detail']}")
        for hint in record.get("attribution", []):
            print(f"  ~ {hint}")
        failed += not record["passed"]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
