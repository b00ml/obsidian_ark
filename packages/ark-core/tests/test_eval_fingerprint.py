"""The experiment fingerprint every eval report carries.

A report is only comparable with another report when both say which code ran, which model
it talked to, which effective configuration was in force and which dataset it scored. The
fingerprint module is the one place that answers all four, so the gate, the corpus profiler
and the offline retrieval run cannot drift apart in what they record.

The scripts are stdlib-only and live outside the pytest tree, so they are loaded by path.
"""

import importlib.util
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

_spec = importlib.util.spec_from_file_location("ark_eval_fingerprint", ROOT / "evals" / "fingerprint.py")
fingerprint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fingerprint)


def git(*args: str, cwd: Path = ROOT) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=True)
    return result.stdout.strip()


# --- code version -----------------------------------------------------------------------


def test_code_version_is_the_short_hash_of_the_checkout_it_runs_from():
    assert fingerprint.code_version(ROOT) == git("rev-parse", "--short", "HEAD")


def test_code_version_is_unknown_outside_a_repository(tmp_path):
    """A tarball or a copied folder must not crash the report; it says it cannot identify itself."""
    assert fingerprint.code_version(tmp_path) == "unknown"


# --- effective configuration ------------------------------------------------------------


def test_config_snapshot_records_the_model_knobs_that_were_in_force():
    snapshot = fingerprint.config_snapshot(
        {
            "ARK_CHAT_MODEL": "openai/deepseek-flash",
            "ARK_CHAT_API_BASE": "https://api.deepseek.com",
            "ARK_EXTRACT_MODEL": "openai/deepseek-flash",
        }
    )

    assert snapshot["model"] == {
        "chat": "openai/deepseek-flash",
        "chat_api_base": "https://api.deepseek.com",
        "extract": "openai/deepseek-flash",
        "extract_api_base": None,
    }


def test_config_snapshot_names_the_provider_keys_present_and_never_their_values():
    snapshot = fingerprint.config_snapshot(
        {"ARK_CHAT_MODEL": "openai/x", "OPENAI_API_KEY": "sk-live-secret", "DEEPSEEK_API_KEY": "sk-other"}
    )

    assert snapshot["providers"] == ["DEEPSEEK_API_KEY", "OPENAI_API_KEY"]
    assert "sk-live-secret" not in json.dumps(snapshot)
    assert "sk-other" not in json.dumps(snapshot)


def test_config_snapshot_of_an_empty_environment_is_all_absent_not_missing():
    snapshot = fingerprint.config_snapshot({})

    assert snapshot["model"] == {"chat": None, "chat_api_base": None, "extract": None, "extract_api_base": None}
    assert snapshot["providers"] == []


def test_config_snapshot_reads_the_process_environment_by_default(monkeypatch):
    monkeypatch.setenv("ARK_CHAT_MODEL", "openai/from-env")

    assert fingerprint.config_snapshot()["model"]["chat"] == "openai/from-env"


def test_model_label_names_the_configured_model_or_says_none():
    assert fingerprint.model_label({"ARK_CHAT_MODEL": "openai/x"}) == "openai/x"
    assert fingerprint.model_label({}) == "none"


# --- dataset version --------------------------------------------------------------------


def test_dataset_version_is_content_addressed(tmp_path):
    dataset = tmp_path / "dataset.json"
    dataset.write_text('{"version": 1}\n', encoding="utf-8")
    first = fingerprint.dataset_version(dataset)
    dataset.write_text('{"version": 2}\n', encoding="utf-8")

    assert fingerprint.dataset_version(dataset) != first
    assert len(first) == 64 and set(first) <= set("0123456789abcdef")


def test_same_bytes_give_the_same_dataset_version(tmp_path):
    one = tmp_path / "one.json"
    two = tmp_path / "two.json"
    for path in (one, two):
        path.write_text('{"cases": []}\n', encoding="utf-8")

    assert fingerprint.dataset_version(one) == fingerprint.dataset_version(two)


def test_dataset_version_of_a_missing_dataset_is_none(tmp_path):
    """A suite with no dataset (the handwritten cases) is not an error."""
    assert fingerprint.dataset_version(tmp_path / "absent.json") is None


def test_dataset_version_hashes_a_directory_of_cases_not_just_one_file(tmp_path):
    """The promoted cases are one JSON file each; the dataset is the set, so it is hashed as one.

    Hashing only a single file would silently return ``None`` for the real case directory, and
    a report that cannot name its dataset is the thing this ticket exists to prevent.
    """
    cases = tmp_path / "cases"
    cases.mkdir()
    (cases / "a.json").write_text('{"id": "a"}\n', encoding="utf-8")
    first = fingerprint.dataset_version(cases)
    (cases / "b.json").write_text('{"id": "b"}\n', encoding="utf-8")

    assert first is not None and len(first) == 64
    assert fingerprint.dataset_version(cases) != first


def test_a_directory_hash_does_not_depend_on_file_order_or_mtime(tmp_path):
    one = tmp_path / "one"
    two = tmp_path / "two"
    for root in (one, two):
        root.mkdir()
    for name, text in (("a.json", '{"id": "a"}\n'), ("b.json", '{"id": "b"}\n')):
        (one / name).write_text(text, encoding="utf-8")
    for name, text in (("b.json", '{"id": "b"}\n'), ("a.json", '{"id": "a"}\n')):
        (two / name).write_text(text, encoding="utf-8")

    assert fingerprint.dataset_version(one) == fingerprint.dataset_version(two)


def test_an_empty_directory_is_a_named_dataset_with_a_hash_not_none(tmp_path):
    """A fresh clone has no promoted cases; the report still says which (empty) set it scored."""
    empty = tmp_path / "cases"
    empty.mkdir()

    assert fingerprint.dataset_version(empty) is not None


# --- the bundle every report carries -----------------------------------------------------


def test_run_fingerprint_carries_the_four_required_fields(tmp_path):
    dataset = tmp_path / "dataset.json"
    dataset.write_text('{"version": 1}\n', encoding="utf-8")

    recorded = fingerprint.run_fingerprint(dataset=dataset, env={"ARK_CHAT_MODEL": "openai/x"})

    assert recorded["ark_version"] == fingerprint.code_version(ROOT)
    assert recorded["model"] == "openai/x"
    assert recorded["config_snapshot"]["model"]["chat"] == "openai/x"
    assert recorded["dataset_version"] == fingerprint.dataset_version(dataset)
    assert set(recorded) == {"ark_version", "model", "config_snapshot", "dataset_version"}


def test_run_fingerprint_without_a_dataset_says_none():
    recorded = fingerprint.run_fingerprint(dataset=None, env={})

    assert recorded["dataset_version"] is None
    assert recorded["model"] == "none"


def test_run_fingerprint_accepts_a_corpus_digest_that_is_not_one_file():
    """A vault corpus is a directory of notes, not a dataset file; its digest is computed by
    the caller and passed in explicitly."""
    recorded = fingerprint.run_fingerprint(corpus="a" * 64)

    assert recorded["dataset_version"] == "a" * 64
