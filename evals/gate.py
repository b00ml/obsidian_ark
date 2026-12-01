"""The gate: may this change ship?

Three suites, one exit code:

* ``offline`` - the retrieval baseline in ``evals/retrieval.py`` scored against the shipped
  query set and synthetic fixture. It starts a real Core and calls ``search``, but never a
  model, so it runs on a laptop with no key at all. This is the only suite that can fail a
  build on a machine with no model configured.
* ``handwritten`` - the six skill cases in ``evals/run.py``: outcome assertions on a throwaway
  vault (files, git, memory, feedback, usage).
* ``loop`` - the promoted cases in ``evals/cases/*.json``: each one came from a real trace that
  went wrong once, so it is a regression test with a named source turn.

A fourth suite, ``gardener``, is **manual only** - it runs when named (``--only gardener``) and
never as part of the gate: it is not in ``SUITES``, so a bare ``python evals/gate.py`` and CI's
``gate.py --json`` do not select it. See ``MANUAL_SUITES`` for why it lives here rather than in a
separate script.

The two model suites need a real model. Without one they report ``SKIP`` and exit 0 by default,
so a laptop without a key can still run ``offline``; ``--strict`` turns that into exit 2, which is
what CI uses so a misconfigured secret fails loudly instead of silently proving nothing.

The report records the experiment fingerprint (code version, model, effective config snapshot,
dataset version) and counts ``passed``, ``failed`` and ``skipped`` separately: a skipped case is
not a passed case, and a report that cannot say which of the three each case was is not evidence.

    python evals/gate.py                 # all three suites
    python evals/gate.py --only offline   # no model needed; the CI-suitable subset
    python evals/gate.py --only loop     # just the promoted cases (what pre-push runs)
    python evals/gate.py --only gardener # the gardener evals (manual only; needs a real model)
    python evals/gate.py --strict --json gate.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

import fingerprint  # noqa: E402
import loop as cases  # noqa: E402
import retrieval  # noqa: E402
import run as handwritten  # noqa: E402

SUITES = ("offline", "handwritten", "loop")
#: Suites that need a chat model. `offline` deliberately is not one of them. `gardener` is here so
#: that naming it without a key prints SKIP and exits 0, like every other model suite: the skip
#: branch is computed from the suites actually selected, so membership here never pulls the
#: gardener into a run that did not ask for it.
MODEL_SUITES = ("handwritten", "loop", "gardener")
#: A suite that runs only when it is named. It is not in `SUITES`, so neither the default `--only`
#: nor CI's bare `gate.py --json` selects it - and the gate never adds a suite to `--only` itself.
#: Naming it is the only way in: `python evals/gate.py --only gardener`.
#:
#: Why here rather than a standalone script: it shares the gate's report, summary, skip and
#: exit-code contract, so the pre-push hook and CI stay byte-identical while a human still asks
#: for the suite by name.
#:
#: Why not the alternative - add it to `SUITES` and accept that a bare local run includes it:
#: `.github/workflows/test.yml` runs `python evals/gate.py --json gate-report.json` with no
#: `--only`, so "a bare local run includes it" and "CI runs it" are the same statement. The ticket
#: forbids the second, so it forbids the first. See `docs/eval-loops.md`.
MANUAL_SUITES = ("gardener",)
LOCAL_ENV = REPO / ".env.eval"
#: The promoted cases are the only suite scored against a committed dataset.
LOOP_DATASET = HERE / "cases"

#: What the offline suite refuses to regress. Baseline on the shipped fixture is 1.000 / 0.986 /
#: 1.000 (recall / mrr / two-char hit rate) with 36 queries; the floor sits below that so a real
#: ranking regression fails while ordinary drift does not. Lowering a floor is a decision, not a
#: fix: say in the commit which cases were traded away and why.
MIN_QUERIES = 30
MIN_RECALL = 0.95
MIN_MRR = 0.90
MIN_TWO_CHAR_HIT_RATE = 0.95


def load_local_env(path: Path = LOCAL_ENV) -> list[str]:
    """Read ``KEY=VALUE`` pairs from an untracked ``.env.eval`` without overriding the shell.

    A key pasted into the wrong field is a likely mistake - `ARK_CHAT_API_BASE=<sk-...>` reads as
    a base URL to this function while the provider key stays empty, and the gate then reports "no
    provider API key", sending the reader after a missing key they actually pasted. A base-URL
    field whose value looks like a secret is therefore reported by name, at the point it is read.
    """
    if not path.is_file():
        return []
    loaded = []
    misplaced = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        value = value.strip().strip('"').strip("'")
        if value.startswith("sk-") and key.upper().endswith(("API_BASE", "_BASE", "URL")):
            misplaced.append(key)
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    for key in misplaced:
        print(
            f"warning: {path.name} sets {key} to something that looks like an API key, not a URL. "
            f"A provider key belongs in DEEPSEEK_API_KEY / OPENAI_API_KEY; check the field.",
            file=sys.stderr,
        )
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


def gardener_case_names() -> list[str]:
    """The gardener suite's case names, imported lazily.

    Lazy because the module lives in `evals/gardener/` with its own `sys.path` setup, and a
    machine with no model must still run `--only offline` without importing it. A broken gardener
    module therefore breaks only `--only gardener`, which is the suite it belongs to.
    """
    import importlib

    runner = importlib.import_module("gardener.runner")
    return list(runner.case_set.CASES)


def run_gardener(names: list[str]) -> list[dict]:
    """Run the gardener suite's cases and shape them like the other suites' rows.

    The gardener writes its own evidence under `.scratch/eval-runs/` (report, clusters, the
    model's answer), so the gate row keeps only what the summary needs: pass/fail, the failed
    check ids, and the 归因 hints.
    """
    import importlib

    runner = importlib.import_module("gardener.runner")
    results = []
    for record in runner.run(names):
        failures = [f"{row['id']}: {row['detail']}" for row in record.get("results", []) if not row["ok"]]
        failures += record.get("errors", [])
        results.append(
            {
                "suite": "gardener",
                "case": record["case"],
                "passed": bool(record.get("passed")),
                "skipped": False,
                "failures": failures,
                "attribution": record.get("attribution", []),
            }
        )
    return results


def run_offline() -> list[dict]:
    """Score the retrieval baseline; never touches a model, so it always runs.

    One case, not many: the suite is a single measurement of the whole shipped query set, and
    turning each query into a "case" would make 36 passing queries hide one that regressed the
    aggregate. The report keeps the per-kind breakdown next to it as evidence.
    """
    failures: list[str] = []
    report: dict = {}
    scratch: Path | None = None
    try:
        query_cases = retrieval.load_cases(retrieval.DEFAULT_SET)
        fixture = retrieval.load_fixture(retrieval.DEFAULT_FIXTURE)
        version = retrieval.fixture_version(fixture)
        scratch = Path(tempfile.mkdtemp(prefix="ark-gate-offline-"))
        vault = retrieval.prepare_vault(scratch / "vault", fixture)
        report = retrieval.run(vault, query_cases, version, retrieval.DEFAULT_K)
    except Exception as exc:  # a suite that cannot run is a failed case, not a crash
        failures.append(repr(exc))
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)

    if report:
        metrics = report["metrics"]
        k = report["k"]
        if metrics["queries"] < MIN_QUERIES:
            failures.append(
                f"only {metrics['queries']} queries scored (expected at least {MIN_QUERIES}); "
                "the set shrank, so the floor no longer covers what it used to"
            )
        for label, value, floor in (
            (f"recall@{k}", metrics[f"recall@{k}"], MIN_RECALL),
            (f"mrr@{k}", metrics[f"mrr@{k}"], MIN_MRR),
            ("two_char_hit_rate", metrics["two_char_hit_rate"], MIN_TWO_CHAR_HIT_RATE),
        ):
            if value is None:
                failures.append(f"{label} could not be measured")
            elif value < floor:
                failures.append(f"{label} {value:.3f} is below the floor {floor:.2f}")
        for miss in report["misses"]:
            failures.append(f"miss: {miss['id']} {miss['query']!r} wanted {miss['target']}")

    return [
        {
            "suite": "offline",
            "case": "retrieval-baseline",
            "passed": not failures,
            "skipped": False,
            "failures": failures,
            "metrics": report.get("metrics"),
        }
    ]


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
    parser.add_argument(
        "--only",
        default=",".join(SUITES),
        help="comma separated: " + ",".join(SUITES) + " (name " + ",".join(MANUAL_SUITES) + " to include it)",
    )
    parser.add_argument("--filter", default=None, help="only run cases whose name contains this")
    parser.add_argument("--strict", action="store_true", help="missing model config is a failure, not a skip")
    parser.add_argument("--json", dest="report", type=Path, default=None, help="write a machine readable report")
    args = parser.parse_args(argv)

    only = [part.strip() for part in args.only.split(",") if part.strip()]
    # A manual suite may be *named* but is never selected for you: `known` is what `--only` accepts,
    # `SUITES` is what a bare run - and therefore CI - selects.
    unknown = [suite for suite in only if suite not in SUITES + MANUAL_SUITES]
    if unknown:
        print(f"unknown suite(s): {', '.join(unknown)}", file=sys.stderr)
        return 2
    if not only:
        print("nothing selected", file=sys.stderr)
        return 2

    load_local_env()
    everything = {
        "offline": ["retrieval-baseline"],
        "handwritten": list(handwritten.CASES),
        "loop": list(cases.load_cases()),
    }
    # Built only for a suite that was asked for: importing the gardener module costs a `sys.path`
    # change, and a run that never names it must not depend on it.
    for suite in MANUAL_SUITES:
        if suite in only:
            everything[suite] = gardener_case_names()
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

    # Only the model suites are gated on a model. Checking this before running anything would
    # make `--only offline` skip on exactly the machine it exists for.
    needs_model = [suite for suite in only if suite in MODEL_SUITES and wanted[suite]]
    reason = handwritten.missing_keys() if needs_model else None
    if reason:
        if args.strict:
            report["skipped"] = True
            report["reason"] = reason
            print(f"FAIL: {reason}")
            _write_report(args.report, report)
            return 2
        # Not strict: run what needs no model, and record the rest as skipped rather than absent.
        # `skipped` stays False - the gate did run - but the reason is kept so a reader can tell
        # a partial run from a full one without reading every case.
        report["reason"] = reason
        print(f"SKIP: {reason} (running only the suites that need no model)")
        for suite in needs_model:
            report["cases"].extend(
                {"suite": suite, "case": name, "passed": False, "skipped": True,
                 "failures": [], "reason": reason}
                for name in wanted[suite]
            )
            wanted[suite] = []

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
        if suite == "offline":
            results = run_offline()
        elif suite == "handwritten":
            results = run_handwritten(names)
        elif suite == "gardener":
            results = run_gardener(names)
        else:
            results = run_loop(names)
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
