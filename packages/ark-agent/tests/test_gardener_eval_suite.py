"""The gardener eval suite is manual-only: selectable by name, never selected for the gate.

This is the ticket's "接入手动套件、CI 门禁不运行它们" rule, asserted rather than asserted-in-prose.
The properties are about `evals/gate.py`'s own selection logic, so they are tested there (by
loading the gate module, not by running the model): a run of the default suites, and a run of the
pre-push `--only loop`, must not include the gardener at all - not as a case, and not as a
skipped row either, because a skipped row in the report is still a claim that the gate considered
it.

Loaded by path like the other `evals/` tests: `evals/` is a script directory, not a package.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
EVALS = ROOT / "evals"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gate():
    # `gate.py` inserts `evals/` on `sys.path` itself and imports its siblings by bare name.
    if str(EVALS) not in sys.path:
        sys.path.insert(0, str(EVALS))
    return load("evals_gate", EVALS / "gate.py")


def test_the_gardener_is_not_in_the_default_suites(gate):
    assert "gardener" not in gate.SUITES
    assert gate.MANUAL_SUITES == ("gardener",)


def test_the_default_only_selection_is_exactly_the_three_suites(gate):
    # The default `--only` is what a bare `python evals/gate.py` runs - and what CI runs.
    assert gate.SUITES == ("offline", "handwritten", "loop")


def test_naming_the_gardener_is_selected_and_skips_without_a_key(gate, monkeypatch):
    """`--only gardener` selects the suite; with no key it reports SKIP and exits 0.

    Exit 2 would mean "unknown suite", which is the regression this guards: the manual suite has
    to be *selectable* even though it is never selected for you.

    The missing key is *stated*, not inherited from the machine. Without this patch the test only
    held on a checkout with no `.env.eval`: on a keyed machine - the dev box, and CI's `evals`
    job - the gate really ran the suite, and `runner.run` crashed on the fabricated case name
    instead of skipping. A test whose subject is "no model configured" has to remove the model
    itself; `test_eval_gate_report.py` patches `missing_keys` the same way.
    """
    monkeypatch.setattr(gate, "gardener_case_names", lambda: ["only-this-one"])
    monkeypatch.setattr(
        gate.handwritten, "missing_keys", lambda: "ARK_CHAT_MODEL is not set"
    )
    assert gate.main(["--only", "gardener"]) == 0
    assert gate.main(["--only", "gardener", "--filter", "no-such-case-anywhere"]) == 2


def test_a_run_that_does_not_name_it_never_imports_it(gate, monkeypatch):
    """"Never selected" includes "never imported": the module is built only for a named suite."""
    called = []
    monkeypatch.setattr(gate, "gardener_case_names", lambda: called.append(True) or [])
    # `--only offline` needs no model, so this runs the whole way through the selection code.
    assert gate.main(["--only", "offline"]) == 0
    assert called == []


def test_an_unknown_suite_is_still_an_error(gate):
    assert gate.main(["--only", "gardenerr"]) == 2


def test_a_crashed_case_is_a_failed_row_not_a_lost_run(monkeypatch):
    """`runner.run` turns any crash into a failed row - including its own unknown-name KeyError.

    This is the regression the keyed-machine failure left behind: the handler read
    `CASES[name]["entry"]` again, so an unknown case name raised a *second* KeyError out of
    `run()` and the whole suite vanished instead of reporting one red row.
    """
    if str(EVALS / "gardener") not in sys.path:
        sys.path.insert(0, str(EVALS / "gardener"))
    if str(EVALS) not in sys.path:
        sys.path.insert(0, str(EVALS))
    runner = load("gardener_runner_under_test", EVALS / "gardener" / "runner.py")
    # The evidence file is a run artefact, not something a unit test should leave behind.
    monkeypatch.setattr(runner, "_write_evidence", lambda records: Path("not-written"))

    records = runner.run(["no-such-case"])

    assert [record["case"] for record in records] == ["no-such-case"]
    assert records[0]["passed"] is False
    assert records[0]["errors"], "the crash has to be reported, not swallowed"


def test_the_gardener_case_list_covers_all_three_entry_points(gate):
    runner = gate.gardener_case_names()
    assert len(runner) >= 5
    # The suite's own module knows the entries; importing it is the honest coverage check.
    if str(EVALS / "gardener") not in sys.path:
        sys.path.insert(0, str(EVALS / "gardener"))
    cases = load("gardener_cases", EVALS / "gardener" / "cases.py")
    assert cases.entries_covered() == set(cases.ENTRIES)
