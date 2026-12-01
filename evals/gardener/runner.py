"""Run one gardener eval case: submit the job, wait for it, grade the report and the vault.

This is the gardener's own loop, shaped like `evals/loop.py` but without the trace-promotion half:
the cases are written, not promoted, because the gardener has no chat entry to record a trace
from - its entry points are plugin routes. The observations are the same public ones the user
sees: the plugin's job route (report/clusters, status, error) and the notes on disk under the job's
own throwaway vault.

    python evals/gardener/run.py                 # every case
    python evals/gardener/run.py duplicates      # named cases
    python evals/gardener/run.py --list
    python evals/gardener/run.py --keep          # keep the throwaway vault for inspection

Without a model the cases print SKIP and the exit code is 0, like every other eval here.

**One submission per case, shared across its checks.** A case looks like it needs four runs
(完全重复 / 含独有信息 / 出处 / 只读 each appear to need the same material), but the checks are
orthogonal readings of one report: the same report answers "did the copies get suggested" and "was
the readonly note spared". So the five graded cases are seven submissions, and the whole suite is
a couple of minutes rather than ten - which is what makes it usable as a manual gate.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
# `run.py` (the shared harness: vault builder, Serve, Chat) lives one level up.
sys.path.insert(0, str(HERE.parent))

import cases as case_set  # noqa: E402
import grades  # noqa: E402
import vault as fixture  # noqa: E402

import run as harness  # noqa: E402  - evals/run.py, the shared vault/serve harness
from ark_core.case_grade import attribute as shared_attribute  # noqa: E402

REPO = HERE.parent.parent
RUNS = REPO / ".scratch" / "eval-runs"

#: How long one gardener job may take. Jobs queue behind a concurrency cap of 2 and each runs a
#: full agent loop over a real model, so the ceiling is generous; the deadline is monotonic and
#: the wait polls the record rather than sleeping a fixed time.
JOB_TIMEOUT = 240.0

#: `[agent] tool_disclosure_threshold` is raised for the suite for the same reason the gardener's
#: own pytest suite raises it: a bare surface already publishes past the default, and then a
#: group's absence would be a disclosure accident rather than the job's own tool policy. This
#: keeps a run comparable across Core versions.
EXTRA_TOML = "\n[agent]\ntool_disclosure_threshold = 1000\n"

#: The gardener's own config keys. `folder` is not here: it is the plugin's setting and defaults to
#: `整理/`, which is what the fixture expects a run to write into.
CONFIG = {"plugins": ["gardener"], "readonly": [fixture.READONLY]}


class Server:
    """A real `ark serve` on a throwaway copy of the eval vault, plus its bearer token.

    `harness.Serve` is reused rather than re-implemented - it already spawns the real process,
    writes `ark.toml`, and waits for the port. The additions here are the gardener's own config
    keys and the plugin-route helpers, which `evals/run.py`'s chat-shaped `Chat` has no use for.
    """

    def __init__(self, files: dict[str, str], config: dict | None = None) -> None:
        self.config = {**CONFIG, **(config or {})}
        # `Serve` writes ark.toml from `harness.ark_toml`, which knows `readonly` and `plugins` but
        # not `[agent]`; the extra table is appended after it writes, before the process starts.
        self.vault = harness.make_vault(files)
        self.serve = harness.Serve(self.vault, self.config)
        self._apply_extra_toml()

    def _apply_extra_toml(self) -> None:
        path = self.vault / "ark.toml"
        path.write_text(path.read_text(encoding="utf-8") + EXTRA_TOML, encoding="utf-8")

    def close(self) -> None:
        self.serve.close()

    # -- plugin routes ------------------------------------------------------------------

    def get(self, path: str, **params) -> dict:
        with httpx.Client(headers=self._auth, timeout=30.0) as client:
            response = client.get(f"{self.base}{path}", params=params)
            if response.status_code >= 400:
                raise RuntimeError(
                    f"GET {path} -> {response.status_code}: {response.text[:400]}"
                )
            return response.json()

    def post(self, path: str, body: dict) -> dict:
        with httpx.Client(headers=self._auth, timeout=30.0) as client:
            response = client.post(f"{self.base}{path}", json=body)
            if response.status_code >= 400:
                raise RuntimeError(
                    f"POST {path} -> {response.status_code}: {response.text[:400]}"
                )
            return response.json()

    @property
    def base(self) -> str:
        return self.serve.base

    @property
    def _auth(self) -> dict:
        return {"Authorization": f"Bearer {self.serve.token}"}


# --------------------------------------------------------------------------- one case


def run_case(name: str, case: dict, keep: bool = False) -> dict:
    """Submit one case's job, wait for it, grade it. Returns the run record."""
    started = datetime.now(timezone.utc).isoformat()
    extra = {"target": case.get("target")} if case.get("target") else {}
    server = None
    try:
        server = Server(fixture.files())
        body = dict(case["job"]["body"])
        if "paths" in body or body.get("entry") == "paths":
            body["paths"] = list(case["sources"])
        if case.get("topic"):
            body["text"] = case["topic"]
        body.update(extra)
        submitted = server.post(f"/v1/plugins/gardener{case['job']['route']}", body)
        job = wait_for(server, submitted["id"])
        graded = grades.Graded(
            vault=server.vault,
            report=job.get("report"),
            plan={"clusters": job.get("clusters")}
            if job.get("kind") == "plan"
            else None,
            sources=list(case.get("sources") or []),
            errors=[job["error"]] if job.get("error") else [],
            job=job,
        )
        results = grades.grade(graded, case["rubric"])
        return {
            "case": name,
            "entry": case["entry"],
            "why": case["why"],
            "started_at": started,
            "job": submitted["id"],
            "kind": job.get("kind"),
            "status": job.get("status"),
            "passed": all(row["ok"] for row in results),
            "results": results,
            "attribution": grades.attribute(results) + shared_attribute([]),
            "report": job.get("report"),
            "clusters": job.get("clusters"),
            "result_text": job.get("result_text"),
            "source_count": job.get("source_count"),
            "usage": job.get("usage"),
        }
    finally:
        if server is not None:
            server.close()
            if keep:
                print(f"kept vault {server.vault}")
            else:
                shutil.rmtree(server.vault, ignore_errors=True)


def wait_for(server: "Server", job_id: str) -> dict:
    """Poll the plugin's job route until the job is terminal; a monotonic deadline, no fixed sleep.

    The plugin route is used rather than `/v1/jobs/<id>` because `job_view` is what the page
    reads: it already parses the report from `result` or `result_text` and has dropped the
    suggestions the vault refuses. Grading the raw record instead would grade a different thing
    than the user is shown.
    """
    deadline = time.monotonic() + JOB_TIMEOUT
    while True:
        job = server.get("/v1/plugins/gardener/job", id=job_id)["job"]
        if job["status"] in ("succeeded", "failed", "interrupted"):
            return job
        if time.monotonic() > deadline:
            raise TimeoutError(
                f"job {job_id} stayed {job['status']} for {JOB_TIMEOUT:.0f}s"
            )
        time.sleep(0.25)


# --------------------------------------------------------------------------- the suite


def run(names: list[str], keep: bool = False) -> list[dict]:
    """Every named case, in declaration order; a crashed case is a failed case.

    The evidence file is written here rather than in `main()` so the gate's `--only gardener`
    path leaves the same record as a direct run: the report, the clusters and the model's own
    answer are what a failure is diagnosed from, and losing them because the caller was the gate
    would make the manual suite's failures unexplainable.
    """
    records = []
    for name in names:
        try:
            records.append(run_case(name, case_set.CASES[name], keep=keep))
        except Exception as exc:  # a crashed case is a failed case, never a silent pass
            # `CASES.get`, not `CASES[name]`: this handler exists to turn *any* crash into a
            # failed row, so it cannot itself be the thing that crashes. An unknown name reaches
            # here as a KeyError from the line above, and reading the entry again here would
            # raise a second time and lose the whole run - which is exactly what happened when
            # `--only gardener` was named on a machine that had a key.
            records.append(
                {
                    "case": name,
                    "entry": case_set.CASES.get(name, {}).get("entry", ""),
                    "passed": False,
                    "results": [],
                    "errors": [repr(exc)],
                    "attribution": [],
                }
            )
    if records:
        print(f"evidence: {_write_evidence(records)}")
    return records


def _write_evidence(records: list[dict]) -> Path:
    RUNS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = RUNS / f"{stamp}-gardener.json"
    target.write_text(
        json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Gardener evals: real model, deterministic grading"
    )
    parser.add_argument("names", nargs="*", help="case names (default: every case)")
    parser.add_argument("--list", action="store_true", help="list the cases and exit")
    parser.add_argument("--keep", action="store_true", help="keep each throwaway vault")
    args = parser.parse_args(argv)

    if args.list:
        for name, case in case_set.CASES.items():
            print(f"{name:16} {case['entry']:8} {case['why']}")
        return 0

    names = args.names or list(case_set.CASES)
    unknown = [name for name in names if name not in case_set.CASES]
    if unknown:
        print(f"unknown cases: {', '.join(unknown)}", file=sys.stderr)
        return 2

    why = harness.missing_keys()
    if why:
        print(f"SKIP: {why}")
        return 0

    records = run(names, keep=args.keep)
    failed = 0
    for record in records:
        print(
            f"{'PASS' if record['passed'] else 'FAIL'} {record['case']} ({record['entry']})"
        )
        for row in record.get("results", []):
            if not row["ok"]:
                print(f"  - {row['id']}: {row['detail']}")
        for error in record.get("errors", []):
            print(f"  - {error}")
        for hint in record.get("attribution", []):
            print(f"  ~ {hint}")
        failed += not record["passed"]
    if records:
        passed = len(records) - failed
        print(f"--\n{len(records)} gardener cases: {passed} passed, {failed} failed")
        print(f"evidence: {_write_evidence(records)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
