"""The eval gate's report contract: a fingerprint, and passed / failed / skipped side by side.

A skipped case is not a passed case. The old report only counted failures, so a run that
proved nothing looked exactly like a run that proved everything. These tests pin the report
shape and the exit codes that carry it, without needing a model or the network.
"""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "evals" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load("ark_eval_gate", "gate.py")
fingerprint = _load("ark_eval_fingerprint_for_gate", "fingerprint.py")


@pytest.fixture
def gate_stub(monkeypatch, tmp_path):
    """Replace the suites with in-memory ones and keep the gate off the network."""
    monkeypatch.setattr(gate, "load_local_env", lambda: [])
    monkeypatch.setattr(gate.handwritten, "missing_keys", lambda: None)
    monkeypatch.setattr(
        gate, "run_offline",
        lambda: [{"suite": "offline", "case": "retrieval-baseline", "passed": True,
                  "skipped": False, "failures": []}])

    def script(handwritten: dict, loop: dict):
        monkeypatch.setattr(gate, "run_handwritten", lambda names: [handwritten[n] for n in names if n in handwritten])
        monkeypatch.setattr(gate, "run_loop", lambda names: [loop[n] for n in names if n in loop])

    monkeypatch.setattr(gate.cases, "load_cases", lambda: {"promoted-a": {}})
    return script


def read_report(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def passed(suite: str, case: str) -> dict:
    return {"suite": suite, "case": case, "passed": True, "failures": []}


def failed(suite: str, case: str) -> dict:
    return {"suite": suite, "case": case, "passed": False, "failures": ["boom"]}


# --- the fingerprint -------------------------------------------------------------------


def test_report_carries_execution_version_model_config_and_dataset_version(gate_stub, tmp_path, monkeypatch):
    monkeypatch.setenv("ARK_CHAT_MODEL", "openai/deepseek-flash")
    gate_stub(
        {"ask": passed("handwritten", "ask")},
        {"promoted-a": passed("loop", "promoted-a")},
    )
    report_path = tmp_path / "gate.json"

    assert gate.main(["--json", str(report_path)]) == 0

    report = read_report(report_path)
    run = report["run"]
    assert run["ark_version"] == fingerprint.code_version(ROOT)
    assert run["model"] == "openai/deepseek-flash"
    assert run["config_snapshot"]["model"]["chat"] == "openai/deepseek-flash"
    # The promoted case set is a directory; the report must name it, not say "unknown".
    assert run["dataset_version"] is not None
    assert len(run["dataset_version"]) == 64


def test_report_keeps_the_dataset_version_of_the_promoted_case_set(gate_stub, tmp_path):
    gate_stub({"ask": passed("handwritten", "ask")}, {"promoted-a": passed("loop", "promoted-a")})
    report_path = tmp_path / "gate.json"

    assert gate.main(["--only", "loop", "--json", str(report_path)]) == 0

    run = read_report(report_path)["run"]
    assert run["dataset_version"] == fingerprint.dataset_version(ROOT / "evals" / "cases")
    assert run["dataset_version"] is not None


def test_a_handwritten_only_run_names_no_case_dataset(gate_stub, tmp_path):
    """The handwritten suite scores no committed dataset; that is `null`, not a wrong hash."""
    gate_stub({"ask": passed("handwritten", "ask")}, {"promoted-a": passed("loop", "promoted-a")})
    report_path = tmp_path / "gate.json"

    assert gate.main(["--only", "handwritten", "--json", str(report_path)]) == 0

    assert read_report(report_path)["run"]["dataset_version"] is None


# --- passed / failed / skipped, side by side ---------------------------------------------


def test_summary_lists_passed_failed_and_skipped_as_separate_counts(gate_stub, tmp_path):
    gate_stub(
        {"ask": passed("handwritten", "ask"), "organize": failed("handwritten", "organize")},
        {"promoted-a": passed("loop", "promoted-a")},
    )
    report_path = tmp_path / "gate.json"

    assert gate.main(["--json", str(report_path)]) == 1

    summary = read_report(report_path)["summary"]
    assert summary["passed"] == 3  # two from the stub, one from the offline suite
    assert summary["failed"] == 1
    assert summary["skipped"] == 0
    assert summary["total"] == 4


def test_a_skipped_case_is_counted_as_skipped_and_never_as_passed(gate_stub, tmp_path):
    gate_stub(
        {"ask": {"suite": "handwritten", "case": "ask", "passed": False, "skipped": True,
                 "reason": "needs a model", "failures": []}},
        {"promoted-a": passed("loop", "promoted-a")},
    )
    report_path = tmp_path / "gate.json"

    # A skip is not a failure: the gate still exits 0 when nothing failed.
    assert gate.main(["--json", str(report_path)]) == 0

    report = read_report(report_path)
    assert report["summary"] == {"total": 3, "passed": 2, "failed": 0, "skipped": 1}
    skipped = [c for c in report["cases"] if c.get("skipped")]
    assert len(skipped) == 1 and skipped[0]["reason"] == "needs a model"


def test_a_case_record_without_a_skipped_flag_counts_as_run(gate_stub, tmp_path):
    gate_stub({"ask": passed("handwritten", "ask")}, {"promoted-a": passed("loop", "promoted-a")})
    report_path = tmp_path / "gate.json"

    assert gate.main(["--json", str(report_path)]) == 0

    assert [case.get("skipped", False) for case in read_report(report_path)["cases"]] == [False, False, False]


# --- the existing skip contract, now with counts ----------------------------------------


def test_missing_model_config_still_runs_the_offline_suite(monkeypatch, tmp_path):
    """No key must not mean no gate.

    The suites that need no model have to run on exactly the machine that has no key - that is
    what makes them worth having. The model cases are recorded as skipped (never as passed) so
    the report still says which of the three outcomes each case had.
    """
    monkeypatch.setattr(gate, "load_local_env", lambda: [])
    monkeypatch.setattr(gate, "run_handwritten", lambda names: pytest.fail("must not run cases without a model"))
    monkeypatch.setattr(gate, "run_loop", lambda names: pytest.fail("must not run cases without a model"))
    monkeypatch.setattr(gate.handwritten, "missing_keys", lambda: "ARK_CHAT_MODEL is not set")
    monkeypatch.setattr(gate.cases, "load_cases", lambda: {"promoted-a": {}})
    monkeypatch.setattr(
        gate, "run_offline",
        lambda: [{"suite": "offline", "case": "retrieval-baseline", "passed": True,
                  "skipped": False, "failures": []}])
    report_path = tmp_path / "gate.json"

    assert gate.main(["--json", str(report_path)]) == 0

    report = read_report(report_path)
    assert report["reason"] == "ARK_CHAT_MODEL is not set"
    assert report["run"]["model"] == "none"
    summary = report["summary"]
    assert summary["passed"] == 1  # the offline suite ran and passed
    assert summary["failed"] == 0
    assert summary["skipped"] > 0  # the model cases are named, not silently absent
    offline = [c for c in report["cases"] if c["suite"] == "offline"]
    assert offline and offline[0]["passed"] is True
    model_cases = [c for c in report["cases"] if c["suite"] != "offline"]
    assert model_cases and all(c["skipped"] for c in model_cases)
    assert not any(c["passed"] for c in model_cases)


def test_strict_makes_missing_model_config_exit_two_and_still_write_the_report(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "load_local_env", lambda: [])
    monkeypatch.setattr(gate.handwritten, "missing_keys", lambda: "no provider API key in the environment")
    report_path = tmp_path / "gate.json"

    assert gate.main(["--strict", "--json", str(report_path)]) == 2

    assert read_report(report_path)["skipped"] is True


def test_the_skip_report_still_carries_the_fingerprint(monkeypatch, tmp_path):
    """The one run that most needs an audit trail is the one that proved nothing."""
    monkeypatch.setattr(gate, "load_local_env", lambda: [])
    monkeypatch.setattr(gate.handwritten, "missing_keys", lambda: "ARK_CHAT_MODEL is not set")
    monkeypatch.delenv("ARK_CHAT_MODEL", raising=False)
    report_path = tmp_path / "gate.json"

    assert gate.main(["--json", str(report_path)]) == 0

    run = read_report(report_path)["run"]
    assert run["ark_version"] == fingerprint.code_version(ROOT)
    assert run["model"] == "none"
    assert run["config_snapshot"]["providers"] == []


# --- the offline suite's floors ---------------------------------------------------------


def _offline_report(monkeypatch, metrics, misses=(), queries=None):
    """Run the offline suite over a stubbed measurement and return its single case."""
    monkeypatch.setattr(gate, "run_offline", gate.run_offline)  # keep the real implementation
    monkeypatch.setattr(
        gate.retrieval, "load_cases", lambda path: [{}])
    monkeypatch.setattr(gate.retrieval, "load_fixture", lambda path: {})
    monkeypatch.setattr(gate.retrieval, "fixture_version", lambda fixture: "fixture-version")
    monkeypatch.setattr(gate.retrieval, "prepare_vault", lambda root, fixture: root)
    monkeypatch.setattr(
        gate.retrieval, "run",
        lambda vault, cases, version, k: {
            "k": 5,
            "metrics": {
                "queries": metrics["queries"] if queries is None else queries,
                "recall@5": metrics["recall"],
                "mrr@5": metrics["mrr"],
                "two_char_hit_rate": metrics["two_char"],
            },
            "by_kind": {},
            "misses": list(misses),
        })
    return gate.run_offline()[0]


def test_the_offline_suite_passes_at_the_measured_baseline(monkeypatch):
    case = _offline_report(monkeypatch, {"queries": 36, "recall": 1.0, "mrr": 0.986, "two_char": 1.0})

    assert case["passed"] is True
    assert case["failures"] == []
    assert case["metrics"]["queries"] == 36


def test_the_offline_suite_fails_when_recall_drops_below_the_floor(monkeypatch):
    """A ranking regression has to fail the gate, not merely be reported.

    The floors sit below the measured baseline so ordinary drift passes; what they refuse is a
    real drop. Without this an offline suite is a dashboard, not a gate.
    """
    case = _offline_report(monkeypatch, {"queries": 36, "recall": 0.80, "mrr": 0.95, "two_char": 1.0})

    assert case["passed"] is False
    assert any("recall@5" in failure for failure in case["failures"])


def test_the_offline_suite_fails_when_the_query_set_shrinks(monkeypatch):
    """A shrunken set makes the floors cover less than they used to, so it is a failure."""
    case = _offline_report(monkeypatch, {"queries": 10, "recall": 1.0, "mrr": 1.0, "two_char": 1.0})

    assert case["passed"] is False
    assert any("queries scored" in failure for failure in case["failures"])


def test_the_offline_suite_names_every_miss(monkeypatch):
    """A failing gate has to say which query broke, not just that the average moved."""
    case = _offline_report(
        monkeypatch,
        {"queries": 36, "recall": 0.95, "mrr": 0.95, "two_char": 1.0},
        misses=[{"id": "q-7", "query": "方舟计划的负责人", "target": "项目/方舟计划.md", "found_at": 9}])

    assert case["passed"] is False
    assert any("q-7" in failure and "方舟计划" in failure for failure in case["failures"])
