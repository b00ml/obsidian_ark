"""The read-only corpus profile: note sizes, tag and link-degree distributions.

Every threshold in the agent plan (resident budget, fold window, single-step cap, neighbour
count) is supposed to come from measured vault shape rather than a guess. That needs one
tool whose whole contract is: measure a vault's notes, print percentiles, change nothing.

The script is stdlib-only and lives outside the pytest tree, so it is loaded by path.
"""

import importlib.util
import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]

_spec = importlib.util.spec_from_file_location("ark_eval_corpus", ROOT / "evals" / "corpus.py")
corpus = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(corpus)


NOTES = {
    "笔记/方舟计划.md": "---\ntags: [项目, 计划]\n---\n# 方舟计划\n\n负责人是小林。\n见 [[笔记/评审流程]]。\n",
    "笔记/评审流程.md": "# 评审流程\n\n先定稿再实现。\n见 [[方舟计划]]。\n",
    "收件箱/随手记.md": "# 随手记\n\n一点想法。\n",
    "raw/只读原文.md": "# 原文\n\n不该被修改。\n",
}


def make_vault(tmp_path: Path, notes: dict[str, str] = NOTES) -> Path:
    vault = tmp_path / "vault"
    vault.mkdir(parents=True, exist_ok=True)
    for rel, text in notes.items():
        path = vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    (vault / "ark.toml").write_text('vault = "."\n', encoding="utf-8")
    git = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com"]
    subprocess.run([*git, "init", "-q"], cwd=vault, check=True, capture_output=True)
    subprocess.run([*git, "add", "-A"], cwd=vault, check=True, capture_output=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "notes"], cwd=vault, check=True, capture_output=True)
    return vault


# --- shape -------------------------------------------------------------------------------


def test_counts_every_note_and_its_characters_and_lines(tmp_path):
    profile = corpus.profile(make_vault(tmp_path))

    assert profile["notes"] == 4
    assert profile["total_chars"] == sum(len(text) for text in NOTES.values())
    assert profile["total_lines"] == sum(len(text.splitlines()) for text in NOTES.values())


def test_size_percentiles_are_p50_p90_p99_over_per_note_values(tmp_path):
    profile = corpus.profile(make_vault(tmp_path))
    chars = sorted(len(text) for text in NOTES.values())

    assert profile["chars"]["p50"] == corpus.percentile(chars, 50)
    assert profile["chars"]["p90"] == corpus.percentile(chars, 90)
    assert profile["chars"]["p99"] == corpus.percentile(chars, 99)
    assert profile["lines"]["p50"] == corpus.percentile(sorted(len(t.splitlines()) for t in NOTES.values()), 50)


def test_percentile_interpolates_rather_than_picking_a_neighbour():
    """A vault of 4 notes must not report P50 by rounding to one of them."""
    assert corpus.percentile([10, 20], 50) == 15
    assert corpus.percentile([10, 20, 30, 40], 50) == 25
    assert corpus.percentile([10, 20, 30, 40], 90) == 37


def test_percentile_of_one_value_is_that_value_and_of_nothing_is_zero():
    assert corpus.percentile([7], 99) == 7
    assert corpus.percentile([], 50) == 0


# --- tags --------------------------------------------------------------------------------


def test_tag_distribution_comes_from_frontmatter_and_inline_tags(tmp_path):
    vault = make_vault(
        tmp_path,
        {
            "a.md": "---\ntags: [alpha, beta]\n---\n# A\n\n#gamma 行内标签。\n",
            "b.md": "---\ntags:\n  - alpha\n---\n# B\n",
            "c.md": "# C\n\n没有标签。\n",
        },
    )

    profile = corpus.profile(vault)

    assert profile["tags"]["notes_with_tags"] == 2
    assert profile["tags"]["counts"] == {"alpha": 2, "beta": 1, "gamma": 1}
    assert profile["tags"]["distinct"] == 3


def test_tags_are_counted_once_per_note_even_when_repeated(tmp_path):
    vault = make_vault(tmp_path, {"a.md": "---\ntags: [dup]\n---\n# A\n\n#dup 又出现一次。\n"})

    assert corpus.profile(vault)["tags"]["counts"] == {"dup": 1}


# --- link degrees ------------------------------------------------------------------------


def test_link_degrees_count_outgoing_and_incoming_separately(tmp_path):
    profile = corpus.profile(make_vault(tmp_path))

    degrees = {row["path"]: row for row in profile["links"]["notes"]}
    assert degrees["笔记/方舟计划.md"]["outgoing"] == 1
    assert degrees["笔记/方舟计划.md"]["incoming"] == 1
    assert degrees["笔记/评审流程.md"]["outgoing"] == 1
    assert degrees["笔记/评审流程.md"]["incoming"] == 1
    assert degrees["收件箱/随手记.md"]["outgoing"] == 0
    assert degrees["收件箱/随手记.md"]["incoming"] == 0


def test_link_summary_reports_orphans_and_the_degree_distribution(tmp_path):
    profile = corpus.profile(make_vault(tmp_path))

    assert profile["links"]["orphans"] == 2
    assert profile["links"]["with_outgoing"] == 2
    assert profile["links"]["out_degree"]["p50"] == corpus.percentile([1, 1, 0, 0], 50)
    assert profile["links"]["in_degree"]["p50"] == corpus.percentile([1, 1, 0, 0], 50)


def test_a_link_to_a_missing_note_is_not_an_edge(tmp_path):
    vault = make_vault(tmp_path, {"a.md": "# A\n\n[[根本没这篇]]\n"})

    profile = corpus.profile(vault)

    assert profile["links"]["notes"][0]["outgoing"] == 0
    assert profile["links"]["dangling_targets"] == 1


# --- it is read-only, and it says what it measured ---------------------------------------


def test_profiling_leaves_the_vault_and_its_git_state_untouched(tmp_path):
    vault = make_vault(tmp_path)

    def snapshot() -> tuple:
        files = {rel: (vault / rel).read_bytes() for rel in NOTES}
        status = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=vault,
                                capture_output=True, text=True, encoding="utf-8", check=True).stdout
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=vault,
                              capture_output=True, text=True, encoding="utf-8", check=True).stdout
        return head, status, files

    before = snapshot()
    corpus.profile(vault)
    corpus.profile(vault)

    assert snapshot() == before


def test_the_profile_records_the_dataset_it_measured(tmp_path):
    vault = make_vault(tmp_path)

    profile = corpus.profile(vault)

    assert profile["dataset"]["path"] == vault.as_posix()
    assert profile["dataset"]["notes"] == 4
    assert len(profile["dataset"]["version"]) == 64


def test_a_vault_with_no_notes_reports_zeros_instead_of_dividing_by_zero(tmp_path):
    vault = make_vault(tmp_path, {})

    profile = corpus.profile(vault)

    assert profile["notes"] == 0
    assert profile["chars"]["p50"] == 0
    assert profile["tags"]["counts"] == {}
    assert profile["links"]["notes"] == []


def test_hidden_directories_are_not_part_of_the_corpus(tmp_path):
    vault = make_vault(tmp_path, {"可见.md": "# 可见\n", ".obsidian/noise.md": "# noise\n", ".ark/x.md": "# x\n"})

    assert corpus.profile(vault)["notes"] == 1


# --- the command line --------------------------------------------------------------------


def test_main_writes_a_json_profile_and_exits_zero(tmp_path, capsys):
    vault = make_vault(tmp_path)
    out = tmp_path / "profile.json"

    assert corpus.main(["--vault", str(vault), "--out", str(out)]) == 0

    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["notes"] == 4
    assert "p90" in written["chars"]


def test_main_prints_a_short_human_summary(tmp_path, capsys):
    vault = make_vault(tmp_path)

    assert corpus.main(["--vault", str(vault)]) == 0

    printed = capsys.readouterr().out
    assert "notes: 4" in printed
    assert "P50" in printed


def test_main_refuses_a_directory_that_is_not_a_vault(tmp_path, capsys):
    empty = tmp_path / "not-a-vault"
    empty.mkdir()

    assert corpus.main(["--vault", str(empty)]) == 2

    assert "not an Ark vault" in capsys.readouterr().err


def test_main_refuses_a_missing_directory(tmp_path, capsys):
    assert corpus.main(["--vault", str(tmp_path / "nowhere")]) == 2

    assert "not an Ark vault" in capsys.readouterr().err


def test_the_reported_profile_carries_the_run_fingerprint(tmp_path):
    """A distribution is only comparable when the run that measured it is identified."""
    spec = importlib.util.spec_from_file_location("ark_eval_fingerprint_for_corpus", ROOT / "evals" / "fingerprint.py")
    fingerprint = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fingerprint)
    out = tmp_path / "profile.json"

    assert corpus.main(["--vault", str(make_vault(tmp_path)), "--out", str(out)]) == 0

    profile = json.loads(out.read_text(encoding="utf-8"))
    assert profile["run"]["ark_version"] == fingerprint.code_version(ROOT)
    assert "config_snapshot" in profile["run"]
    assert profile["run"]["dataset_version"] == profile["dataset"]["version"]
