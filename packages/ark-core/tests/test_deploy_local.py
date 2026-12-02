"""Pure parsing behavior for the repository-level local deploy helper."""

import importlib.util
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "deploy_local.py"
SPEC = importlib.util.spec_from_file_location("deploy_local", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
deploy_local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deploy_local)


@pytest.mark.parametrize(
    ("listen", "expected"),
    [
        ("127.0.0.1:8650", 8650),
        ("[::1]:9321", 9321),
        ("127.0.0.1:0", None),
        ("127.0.0.1:65536", None),
        ("127.0.0.1:abc", None),
        ("missing-port", None),
    ],
)
def test_parse_listen_port(listen, expected):
    assert deploy_local.parse_listen_port(listen) == expected


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("plugins: enabled ['collect'], code f98d958", "f98d958"),
        ("plugins: enabled [], code unknown", "unknown"),
        ("plugins: enabled []", None),
        ("plugins: enabled [], code xyz1234", None),
    ],
)
def test_startup_code(line, expected):
    assert deploy_local.startup_code(line) == expected


def test_startup_code_matches_repository_identity():
    line = "plugins: enabled ['collect'], code f98d958"

    assert deploy_local.startup_code(line) == "f98d958"
    assert deploy_local.startup_code(line) != "171d3eb"


def test_linked_worktree_detection_and_restart_guard(tmp_path, monkeypatch):
    main_repo = tmp_path / "main"
    (main_repo / ".git").mkdir(parents=True)
    assert deploy_local.is_linked_worktree(main_repo) is False

    wt = tmp_path / "wt-01"
    wt.mkdir()
    (wt / ".git").write_text("gitdir: ../main/.git/worktrees/wt-01\n", encoding="utf-8")
    assert deploy_local.is_linked_worktree(wt) is True

    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setattr(deploy_local, "find_repo_root", lambda _start: wt)
    code = deploy_local.main(["--vault", str(vault), "--restart", "--skip-build"])
    assert code == deploy_local.EXIT_USAGE
