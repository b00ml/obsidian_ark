"""The gate: may this change ship?

Two suites, one exit code:

* ``handwritten`` - the six skill cases in ``evals/run.py``: outcome assertions on a throwaway
  vault (files, git, memory, feedback, usage).
* ``loop`` - the promoted cases in ``evals/cases/*.json``: each one came from a real trace that
  went wrong once, so it is a regression test with a named source turn.

Both need a real model. Without one the gate prints ``SKIP`` and exits 0 by default, so a laptop
without a key can still run the fast checks; ``--strict`` turns that into exit 2, which is what CI
uses so a misconfigured secret fails loudly instead of silently proving nothing.

The report records the experiment fingerprint (code version, model, effective config snapshot,
dataset version) and counts ``passed``, ``failed`` and ``skipped`` separately: a skipped case is
not a passed case, and a report that cannot say which of the three each case was is not evidence.

    python evals/gate.py                 # both suites
    python evals/gate.py --only loop     # just the promoted cases (what pre-push runs)
    python evals/gate.py --strict --json gate.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

import fingerprint  # noqa: E402
import loop as cases  # noqa: E402
import run as handwritten  # noqa: E402

SUITES = ("handwritten", "loop")
LOCAL_ENV = REPO / ".env.eval"
#: The promoted cases are the only suite scored against a committed dataset.
LOOP_DATASET = HERE / "cases"


def load_local_env(path: Path = LOCAL_ENV) -> list[str]:
    """Read ``KEY=VALUE`` pairs from an untracked ``.env.eval`` without overriding the shell."""
    if not path.is_file():
        return []
    loaded = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def run_handwritten(names: list[str]) -> list[dict]:
    results = []
    for name in names:
        try:
            failures = handwritten.CASES[name]()
        except Exception as exc:  # a crashed case is a failed case
            failures = [repr(exc)]
        results.append(
            {"suite": "handwritten", "case": name, "passed": not failures, "skipped": False, "failures": failures}
        )
    return results


def run_loop(names: list[str]) -> list[dict]:
    loaded = cases.load_cases()
    results = []
    for name in names:
        try:
            record = cases.run_and_record(loaded[name])
        except Exception as exc:  # a crashed case is a failed case
            record = {"case": name, "passed": False, "results": [], "errors": [repr(exc)], "attribution": []}
        failures = [f"{item['id']}: {item['detail']}" for item in record.get("results", []) if not item["ok"]]
        failures += record.get("errors", [])
        results.append(
            {
                "suite": "loop",
                "case": name,
                "passed": bool(record.get("passed")),
                "skipped": bool(record.get("skipped")),
                "failures": failures,
                "attribution": record.get("attribution", []),
            }
        )
    return results


def summarize(results: list[dict]) -> dict:
    """Count the three outcomes separately: a skip is neither a pass nor a failure."""
    counted = [item for item in results if not item.get("skipped")]
    return {
        "total": len(results),
        "passed": sum(1 for item in counted if item["passed"]),
        "failed": sum(1 for item in counted if not item["passed"]),
        "skipped": len(results) - len(counted),
    }


def select(only: list[str], everything: dict[str, list[str]], pattern: str | None) -> dict[str, list[str]]:
    chosen = {suite: everything[suite] for suite in only}
    if pattern:
        chosen = {suite: [name for name in names if pattern in name] for suite, names in chosen.items()}
    return chosen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the eval gate: handwritten cases + promoted cases")
    parser.add_argument("--only", default=",".join(SUITES), help="comma separated: handwritten,loop")
    parser.add_argument("--filter", default=None, help="only run cases whose name contains this")
    parser.add_argument("--strict", action="store_true", help="missing model config is a failure, not a skip")
    parser.add_argument("--json", dest="report", type=Path, default=None, help="write a machine readable report")
    args = parser.parse_args(argv)

    only = [part.strip() for part in args.only.split(",") if part.strip()]
    unknown = [suite for suite in only if suite not in SUITES]
    if unknown:
        print(f"unknown suite(s): {', '.join(unknown)}", file=sys.stderr)
        return 2
    if not only:
        print("nothing selected", file=sys.stderr)
        return 2

    load_local_env()
    everything = {
        "handwritten": list(handwritten.CASES),
        "loop": list(cases.load_cases()),
    }
    wanted = select(only, everything, args.filter)
    if args.filter and not any(wanted.values()):
        print(f"no case matched {args.filter!r}", file=sys.stderr)
        return 2

    report: dict = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "run": fingerprint.run_fingerprint(dataset=LOOP_DATASET if "loop" in only else None),
        "skipped": False,
        "reason": None,
        "cases": [],
        "summary": summarize([]),
    }

    # An empty suite is not a failure: a fresh clone has no promoted cases yet.
    if not any(wanted.values()):
        print("SKIP: nothing to run (no cases selected)")
        _write_report(args.report, report)
        return 0

    reason = handwritten.missing_keys()
    if reason:
        report["skipped"] = True
        report["reason"] = reason
        label = "FAIL" if args.strict else "SKIP"
        print(f"{label}: {reason}")
        _write_report(args.report, report)
        return 2 if args.strict else 0

    if os.environ.get("ARK_SKIP_EVALS") == "1":
        report["skipped"] = True
        report["reason"] = "ARK_SKIP_EVALS=1"
        print("SKIP: ARK_SKIP_EVALS=1 (the gate did not run)")
        _write_report(args.report, report)
        return 0

    for suite in only:
        names = wanted[suite]
        if not names:
            continue
        print(f"== {suite} ({len(names)}) ==")
        results = run_handwritten(names) if suite == "handwritten" else run_loop(names)
        report["cases"].extend(results)
        for item in results:
            if item.get("skipped"):
                print(f"SKIP {item['case']}")
                if item.get("reason"):
                    print(f"  - {item['reason']}")
                continue
            print(f"{'PASS' if item['passed'] else 'FAIL'} {item['case']}")
            for line in item["failures"]:
                print(f"  - {line}")
            for hint in item.get("attribution", []):
                print(f"  ~ {hint}")

    summary = summarize(report["cases"])
    report["summary"] = summary
    failed = [item for item in report["cases"] if not item["passed"] and not item.get("skipped")]
    print("--")
    if failed:
        print(
            f"{summary['total']} cases: {summary['passed']} passed, {summary['failed']} failed "
            f"({', '.join(item['case'] for item in failed)}), {summary['skipped']} skipped"
        )
    else:
        print(f"{summary['total']} cases: {summary['passed']} passed, {summary['skipped']} skipped")
    _write_report(args.report, report)
    return 1 if failed else 0


def _write_report(path: Path | None, report: dict) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
