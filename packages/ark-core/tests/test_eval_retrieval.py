"""The offline retrieval benchmark: Recall@5, MRR@5 and the two-character term hit rate.

Retrieval quality has to be measurable without a model key, or the search rewrite in the next
ticket has no baseline to beat. This runs real queries against a real `ark serve` on a synthetic
vault, so it exercises the same index and the same `search` tool a host calls.

The metric functions are pure, so they are pinned here independently of any server. The query
set format is pinned too: a benchmark whose cases cannot be read is not a benchmark.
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


retrieval = _load("ark_eval_retrieval", "retrieval.py")


# --- the metrics --------------------------------------------------------------------------


def test_recall_at_5_is_the_share_of_queries_whose_target_is_in_the_top_five():
    assert retrieval.recall_at([1, 3, 5], 5) == 1.0
    assert retrieval.recall_at([6], 5) == 0.0
    assert retrieval.recall_at([2, 6], 5) == 0.5


def test_recall_at_5_of_no_queries_is_zero_not_a_crash():
    assert retrieval.recall_at([], 5) == 0.0


def test_mrr_at_5_uses_the_first_correct_rank_and_ignores_ranks_past_the_cutoff():
    assert retrieval.mrr_at([1, 2], 5) == pytest.approx((1 + 0.5) / 2)
    assert retrieval.mrr_at([5], 5) == pytest.approx(0.2)
    assert retrieval.mrr_at([6], 5) == 0.0
    assert retrieval.mrr_at([], 5) == 0.0


def test_mrr_at_5_averages_over_all_queries_including_the_misses():
    """A miss must pull the average down; dropping it would make a broken index look fine."""
    assert retrieval.mrr_at([1, 6], 5) == pytest.approx(0.5)


def test_the_cutoff_is_a_parameter_not_a_constant():
    assert retrieval.recall_at([6], 10) == 1.0
    assert retrieval.mrr_at([6], 10) == pytest.approx(1 / 6)


# --- two-character terms -----------------------------------------------------------------


def test_two_character_hit_rate_counts_queries_whose_short_term_was_found():
    rows = [
        {"two_char_terms": ["记忆", "断点"], "two_char_hit": True},
        {"two_char_terms": ["双链"], "two_char_hit": False},
    ]

    assert retrieval.two_char_hit_rate(rows) == 0.5


def test_a_query_without_a_two_character_term_is_not_counted():
    rows = [{"two_char_terms": [], "two_char_hit": False}, {"two_char_terms": ["记忆"], "two_char_hit": True}]

    assert retrieval.two_char_hit_rate(rows) == 1.0
    assert retrieval.two_char_hit_rate([{"two_char_terms": [], "two_char_hit": False}]) is None


def test_two_character_terms_are_the_cjk_bigrams_and_single_characters_of_a_query():
    """The trigram index is blind to these, so the benchmark has to name them explicitly."""
    assert retrieval.two_char_terms("记忆 断点") == ["记忆", "断点"]
    assert retrieval.two_char_terms("双链笔记") == ["双链", "链笔", "笔记"]
    assert retrieval.two_char_terms("search 记忆") == ["记忆"]
    assert retrieval.two_char_terms("rust") == []


# --- the query set ------------------------------------------------------------------------


def write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def case(**overrides) -> dict:
    base = {"id": "q1", "query": "记忆 断点", "target": "笔记/记忆与断点.md", "kind": "two_char", "rationale": "标题即答案"}
    base.update(overrides)
    return base


def test_load_cases_accepts_the_documented_shape(tmp_path):
    path = write_jsonl(tmp_path / "set.jsonl", [case(id="a"), case(id="b", query="方舟计划 负责人", kind="multi_word")])

    loaded = retrieval.load_cases(path)

    assert [item["id"] for item in loaded] == ["a", "b"]
    assert loaded[1]["query"] == "方舟计划 负责人"


@pytest.mark.parametrize(
    "bad, message",
    [
        (case(kind="guess"), "kind"),
        (case(target=""), "target"),
        (case(id=""), "id"),
        (case(query=" "), "query"),
        (case(rationale=""), "rationale"),
        (case(target=["a.md"]), "target"),
    ],
)
def test_load_cases_rejects_a_malformed_case_and_says_which_field(tmp_path, bad, message):
    path = write_jsonl(tmp_path / "set.jsonl", [bad])

    with pytest.raises(retrieval.SetFormatError, match=message):
        retrieval.load_cases(path)


def test_load_cases_rejects_duplicate_ids_and_bad_json(tmp_path):
    with pytest.raises(retrieval.SetFormatError, match="duplicate"):
        retrieval.load_cases(write_jsonl(tmp_path / "dup.jsonl", [case(id="a"), case(id="a")]))
    broken = tmp_path / "broken.jsonl"
    broken.write_text("{nope\n", encoding="utf-8")
    with pytest.raises(retrieval.SetFormatError, match=r"broken\.jsonl:1"):
        retrieval.load_cases(broken)


def test_the_shipped_query_set_is_large_enough_and_covers_every_kind():
    """The ticket asks for roughly 35-40 cases covering two-character terms, multi-word
    modifiers and cross-note themes. A set that quietly shrinks proves less each time."""
    loaded = retrieval.load_cases(ROOT / "evals" / "retrieval" / "cases.jsonl")

    assert 35 <= len(loaded) <= 40
    assert {item["kind"] for item in loaded} == set(retrieval.KINDS)
    assert len({item["id"] for item in loaded}) == len(loaded)


def test_every_shipped_case_names_a_note_that_its_own_fixture_vault_contains():
    fixture = retrieval.load_fixture(ROOT / "evals" / "retrieval" / "fixture")
    loaded = retrieval.load_cases(ROOT / "evals" / "retrieval" / "cases.jsonl")

    missing = [item["id"] for item in loaded if item["target"] not in fixture]
    assert not missing, f"cases point at notes their fixture does not have: {missing}"


def test_the_shipped_fixture_is_a_real_note_tree():
    """The synthetic vault is the dataset: it must be versioned with the cases, not rebuilt."""
    fixture = retrieval.load_fixture(ROOT / "evals" / "retrieval" / "fixture")

    assert len(fixture) >= 20
    assert all(rel.endswith(".md") for rel in fixture)
    assert sum(text.startswith("---") for text in fixture.values()) >= 5  # tagged notes


# --- scoring one query against real search results -----------------------------------------


def test_a_hit_inside_the_cutoff_records_its_rank():
    row = retrieval.score_case(case(), ["别的.md", "笔记/记忆与断点.md", "第三.md"])

    assert row["rank"] == 2
    assert row["hit"] is True


def test_a_target_outside_the_cutoff_records_a_miss_and_its_rank_when_known():
    results = ["a.md", "b.md", "c.md", "d.md", "e.md", "笔记/记忆与断点.md"]

    row = retrieval.score_case(case(), results)

    assert row["hit"] is False
    assert row["rank"] is None
    assert row["found_at"] == 6


def test_a_target_nowhere_in_the_results_is_a_miss_with_no_rank():
    row = retrieval.score_case(case(), ["a.md", "b.md"])

    assert row["hit"] is False
    assert row["rank"] is None
    assert row["found_at"] is None


def test_scoring_uses_the_first_rank_when_a_target_appears_twice():
    row = retrieval.score_case(case(), ["笔记/记忆与断点.md", "x.md", "笔记/记忆与断点.md"])

    assert row["rank"] == 1


# --- the report ---------------------------------------------------------------------------


def test_report_records_metrics_the_fingerprint_and_the_dataset_version():
    rows = [
        retrieval.score_case(case(id="a"), ["笔记/记忆与断点.md"]),
        retrieval.score_case(case(id="b"), ["x.md"]),
    ]

    report = retrieval.build_report(rows, dataset_version="d" * 64, run={"ark_version": "abc"})

    assert report["metrics"]["recall@5"] == 0.5
    assert report["metrics"]["mrr@5"] == pytest.approx(0.5)
    assert report["metrics"]["queries"] == 2
    assert report["run"]["ark_version"] == "abc"
    assert report["run"]["dataset_version"] == "d" * 64
    assert report["k"] == 5


def test_report_breaks_the_metrics_down_per_kind():
    rows = [
        retrieval.score_case(case(id="a", kind="two_char"), ["笔记/记忆与断点.md"]),
        retrieval.score_case(case(id="b", kind="multi_word"), ["x.md"]),
    ]

    report = retrieval.build_report(rows, dataset_version="d" * 64, run={})

    assert report["by_kind"]["two_char"]["recall@5"] == 1.0
    assert report["by_kind"]["multi_word"]["recall@5"] == 0.0


def test_report_lists_every_miss_so_a_failure_can_be_diagnosed():
    rows = [retrieval.score_case(case(id="miss"), ["x.md"])]

    report = retrieval.build_report(rows, dataset_version="d" * 64, run={})

    assert report["misses"] == [{"id": "miss", "query": "记忆 断点", "target": "笔记/记忆与断点.md", "found_at": None}]
