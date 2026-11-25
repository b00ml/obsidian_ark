"""The startup code identity: a running serve must say which code it runs."""

import subprocess

from ark_core.identity import _short_hash, code_identity


def test_hash_of_a_git_repository(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "f.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "one"], cwd=tmp_path, check=True)
    expected = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True, encoding="utf-8").strip()[:7]
    assert _short_hash(tmp_path) == expected


def test_hash_finds_the_repository_above_the_source_directory(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "f.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "one"], cwd=tmp_path, check=True)
    expected = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True, encoding="utf-8").strip()[:7]
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    assert _short_hash(nested) == expected


def test_hash_falls_back_to_unknown_outside_a_repository(tmp_path):
    assert _short_hash(tmp_path) == "unknown"


def test_process_identity_is_a_short_hash_or_unknown():
    assert code_identity() == "unknown" or (len(code_identity()) == 7 and all(c in "0123456789abcdef" for c in code_identity()))
