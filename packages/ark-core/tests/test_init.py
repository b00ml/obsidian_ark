"""`ark init` prepares a fresh vault: git repo, token in .env, .gitignore, minimal ark.toml."""

import subprocess
import sys
import tomllib


def run_init(cwd):
    return subprocess.run(
        [sys.executable, "-m", "ark_core", "init"],
        cwd=cwd,
        capture_output=True,
        text=True, encoding="utf-8",
        check=True,
    )


def read_token(vault) -> str:
    for line in (vault / ".env").read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key == "ARK_TOKEN":
            return value
    raise AssertionError(".env has no ARK_TOKEN")


def test_init_prepares_a_plain_directory(tmp_path):
    (tmp_path / "笔记.md").write_text("# 笔记\n", encoding="utf-8")

    run_init(tmp_path)

    assert (tmp_path / ".git").exists()
    assert len(read_token(tmp_path)) >= 32
    assert ".ark/" in (tmp_path / ".gitignore").read_text(encoding="utf-8").splitlines()
    config = tomllib.loads((tmp_path / "ark.toml").read_text(encoding="utf-8"))
    assert config["vault"] == "."
    assert config["readonly"] == ["raw/"]
    assert config["core"]["extensions"] == ["ark-bili", "ark-article"]


def test_init_keeps_existing_token_and_config(tmp_path):
    run_init(tmp_path)
    token = read_token(tmp_path)
    (tmp_path / "ark.toml").write_text('vault = "."\nreadonly = ["raw/", "clips/"]\n', encoding="utf-8")
    (tmp_path / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
    before = {p.name: p.read_text(encoding="utf-8") for p in (tmp_path / "ark.toml", tmp_path / ".env")}

    run_init(tmp_path)

    assert read_token(tmp_path) == token
    assert (tmp_path / "ark.toml").read_text(encoding="utf-8") == before["ark.toml"]
    assert (tmp_path / ".env").read_text(encoding="utf-8") == before[".env"]
    ignored = (tmp_path / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ignored.count(".ark/") == 1 and "*.tmp" in ignored
