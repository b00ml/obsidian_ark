"""The path guard's second job (design.md §4.1): tools never touch Ark's own files.

General tools refuse any path with a dot-prefixed segment (`.git`, `.ark`, `.env`,
`.obsidian`), the root `ark.toml`, and the `ark/` state directory. `write`, `patch`
and `set_props` only handle `.md` notes.
"""

import subprocess

import pytest

HIDDEN_READS = [
    ".env",
    ".git/config",
    ".ark/core.lock",
    "ark.toml",
    "ARK.toml",
    "ark/memory/偏好.md",
    "Ark/memory/偏好.md",
    "笔记/../.env",
    "./.env",
]

HIDDEN_WRITES = [
    ".env",
    ".git/hooks/pre-commit",
    ".git/config",
    ".obsidian/app.md",
    ".ark/x.md",
    "笔记/.隐藏.md",
    "ark.toml",
    "ark/memory/x.md",
    "ark/feedback.jsonl",
]


def head(vault):
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout.strip()


@pytest.fixture
def state_files(ark_server):
    """Real files at the places the guard must protect, so a leak is observable."""
    vault = ark_server.vault
    (vault / "ark" / "memory").mkdir(parents=True)
    (vault / "ark" / "memory" / "偏好.md").write_text("私有记忆", encoding="utf-8")
    (vault / ".ark").mkdir(exist_ok=True)
    (vault / ".ark" / "core.lock").write_text("lock", encoding="utf-8")
    return vault


@pytest.mark.parametrize("path", HIDDEN_READS)
def test_read_refuses_ark_own_files(ark_server, state_files, path):
    result = ark_server.call("read", path=path)

    assert result.is_error
    text = str(result.content)
    assert ark_server.token not in text
    assert "私有记忆" not in text


@pytest.mark.parametrize("path", HIDDEN_WRITES)
def test_write_refuses_ark_own_files(ark_server, state_files, path):
    before = head(ark_server.vault)
    existed = (ark_server.vault / path).exists()
    content_before = (ark_server.vault / path).read_bytes() if existed else None

    result = ark_server.call("write", path=path, content="x", mode="overwrite")

    assert result.is_error
    assert head(ark_server.vault) == before
    target = ark_server.vault / path
    assert target.exists() == existed
    if existed and target.is_file():
        assert target.read_bytes() == content_before


@pytest.mark.parametrize("path", ["笔记/备忘.txt", "笔记/脚本.sh", "笔记/无后缀"])
def test_write_only_accepts_markdown(ark_server, path):
    before = head(ark_server.vault)

    result = ark_server.call("write", path=path, content="x", mode="create")

    assert result.is_error
    assert not (ark_server.vault / path).exists()
    assert head(ark_server.vault) == before


def test_write_accepts_uppercase_md_extension(ark_server):
    ark_server.text("write", path="笔记/大写.MD", content="x", mode="create")

    assert (ark_server.vault / "笔记" / "大写.MD").exists()


def test_patch_and_set_props_refuse_ark_own_files(ark_server, state_files):
    before = head(ark_server.vault)
    config = (ark_server.vault / "ark.toml").read_text(encoding="utf-8")

    patched = ark_server.call("patch", path="ark.toml", find="readonly", replace="nothing")
    props = ark_server.call("set_props", path="ark/memory/偏好.md", props={"status": "confirmed"})

    assert patched.is_error
    assert props.is_error
    assert (ark_server.vault / "ark.toml").read_text(encoding="utf-8") == config
    assert (ark_server.vault / "ark" / "memory" / "偏好.md").read_text(encoding="utf-8") == "私有记忆"
    assert head(ark_server.vault) == before


def test_move_refuses_ark_own_files_on_either_side(ark_server, state_files):
    into = ark_server.call("move", src="收件箱.md", dst=".git/hooks/pre-commit.md")
    out_of = ark_server.call("move", src="ark/memory/偏好.md", dst="偏好.md")

    assert into.is_error
    assert out_of.is_error
    assert (ark_server.vault / "收件箱.md").exists()
    assert (ark_server.vault / "ark" / "memory" / "偏好.md").exists()


def test_links_search_and_history_filters_refuse_ark_own_paths(ark_server, state_files):
    assert ark_server.call("links", path=".env").is_error
    assert ark_server.call("search", query="私有", path="ark").is_error
    assert ark_server.call("history", path=".git/config").is_error


def test_symlink_into_dot_git_is_rejected(ark_server):
    link = ark_server.vault / "笔记" / "指向.md"
    try:
        link.symlink_to(ark_server.vault / ".git" / "config")
    except OSError:
        pytest.skip("cannot create symlinks on this machine")

    assert ark_server.call("read", path="笔记/指向.md").is_error
    assert ark_server.call("write", path="笔记/指向.md", content="x", mode="overwrite").is_error


def test_ordinary_notes_still_work(ark_server):
    assert ark_server.text("read", path="笔记/读书/三体.md")
    ark_server.text("write", path="新笔记.md", content="内容", mode="create")
    assert (ark_server.vault / "新笔记.md").read_text(encoding="utf-8") == "内容"
