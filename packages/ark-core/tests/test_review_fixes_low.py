"""Regressions from the M0 code review (L1-L7), observed through tools, vault files and git."""

import os
import subprocess
import sys

import pytest
from conftest import ArkServer, _free_port, _read_token, _wait_until_listening
from test_history_undo import read, sha_of, subjects
from test_links import add_notes, links


def text_of(result) -> str:
    return "".join(block.text for block in result.content)


@pytest.fixture
def empty_ark(tmp_path):
    """`ark serve` on a git repo that has no commit yet."""
    vault = tmp_path / "vault"
    vault.mkdir()
    port = _free_port()
    subprocess.run(["git", "init", "-q"], cwd=vault, check=True, capture_output=True)
    (vault / "ark.toml").write_text(
        f'vault = "{vault.as_posix()}"\n\n[core]\nlisten = "127.0.0.1:{port}"\n', encoding="utf-8"
    )
    subprocess.run([sys.executable, "-m", "ark_core", "init"], cwd=vault, check=True, capture_output=True)
    log = tmp_path / "ark-serve.log"
    logfile = log.open("wb")
    proc = subprocess.Popen(
        [sys.executable, "-m", "ark_core", "serve"], cwd=vault, stdout=logfile, stderr=subprocess.STDOUT
    )
    _wait_until_listening(proc, port, log)
    yield ArkServer(vault, port, _read_token(vault), log)
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    logfile.close()


# L1: writing what the note already says is a no-op, reported like patch does.
@pytest.mark.parametrize("call", [
    {"path": "收件箱.md", "content": "# 收件箱\n\n待整理。\n", "mode": "overwrite"},
    {"path": "收件箱.md", "content": "", "mode": "append"},
])
def test_write_with_nothing_to_change_is_a_clean_error(ark_server, call):
    before = subjects(ark_server.vault)

    result = ark_server.call("write", **call)

    assert result.is_error
    assert "nothing to change" in text_of(result)
    assert "CalledProcessError" not in text_of(result) and "Command" not in text_of(result)
    assert subjects(ark_server.vault) == before


# L2: a vault with no commit yet still has a (empty) history, and its first Ark commit can be undone.
def test_history_on_a_vault_without_commits_is_empty(empty_ark):
    result = empty_ark.call("history")

    assert not result.is_error, text_of(result)
    assert text_of(result) == ""


def test_undo_of_the_root_commit(empty_ark):
    vault = empty_ark.vault
    empty_ark.text("write", path="第一篇.md", content="# 第一篇\n", mode="create")
    root = sha_of(vault)

    empty_ark.text("undo", commit=root)

    assert not (vault / "第一篇.md").exists()
    assert "undo" in subjects(vault)[0]


def test_undo_range_that_starts_at_the_root_commit(empty_ark):
    vault = empty_ark.vault
    empty_ark.text("write", path="第一篇.md", content="# 第一篇\n", mode="create")
    root = sha_of(vault)
    empty_ark.text("write", path="第二篇.md", content="# 第二篇\n", mode="create")
    last = sha_of(vault)

    empty_ark.text("undo", **{"from": root, "to": last})

    assert not (vault / "第一篇.md").exists()
    assert not (vault / "第二篇.md").exists()


# L3: an agent sends "\n"; notes saved with CRLF must still match, and keep their line endings.
def test_patch_finds_text_across_crlf_line_breaks(ark_server):
    add_notes(ark_server.vault, {"笔记/日志.md": "# 日志\r\n\r\n第一行\r\n第二行\r\n第三行\r\n"})

    ark_server.text("patch", path="笔记/日志.md", find="第一行\n第二行", replace="甲\n乙")

    with open(ark_server.vault / "笔记/日志.md", encoding="utf-8", newline="") as f:
        assert f.read() == "# 日志\r\n\r\n甲\r\n乙\r\n第三行\r\n"


# L4: set_props keeps a BOM in front of the one frontmatter block and does not retype strings.
def test_set_props_on_a_note_with_a_bom_edits_the_existing_frontmatter(ark_server):
    add_notes(ark_server.vault, {"笔记/带BOM.md": "﻿---\ntitle: 旧\n---\n正文\n"})

    ark_server.text("set_props", path="笔记/带BOM.md", props={"status": "done"})

    with open(ark_server.vault / "笔记/带BOM.md", encoding="utf-8", newline="") as f:
        assert f.read() == "﻿---\ntitle: 旧\nstatus: done\n---\n正文\n"


def test_set_props_quotes_strings_that_yaml_would_read_as_dates(ark_server):
    ark_server.text("set_props", path="笔记/方舟计划.md", props={"created": "2024-01-01"})

    assert 'created: "2024-01-01"' in read(ark_server.vault, "笔记/方舟计划.md")


# L5: link syntax a real note can contain.
def test_markdown_link_to_a_file_name_with_parentheses(ark_server):
    add_notes(ark_server.vault, {"图(1).md": "# 图\n", "笔记/引用.md": "见 [图](../图(1).md)。\n"})

    assert links(ark_server, "笔记/引用.md")["outgoing"] == ["图(1).md"]
    assert links(ark_server, "图(1).md")["backlinks"] == ["笔记/引用.md"]


def test_markdown_link_whose_text_contains_brackets(ark_server):
    add_notes(ark_server.vault, {"笔记/引用.md": "见 [计划 [草稿]](方舟计划.md)。\n"})

    assert links(ark_server, "笔记/引用.md")["outgoing"] == ["笔记/方舟计划.md"]


# L6: a symlinked note that points outside the vault is not part of the vault.
@pytest.fixture
def outside_note(ark_server, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("# 外部\n\n萤火虫口令 [[方舟计划]]\n", encoding="utf-8")
    try:
        (ark_server.vault / "外链.md").symlink_to(outside)
    except OSError as e:
        pytest.skip(f"cannot create symlinks here: {e}")
    return outside


def test_search_ignores_a_symlinked_note_outside_the_vault(ark_server, outside_note):
    result = ark_server.call("search", query="萤火虫口令")

    assert not result.is_error
    assert result.structured_content["result"] == []


def test_links_ignore_a_symlinked_note_outside_the_vault(ark_server, outside_note):
    assert links(ark_server, "笔记/方舟计划.md")["backlinks"] == []


# L7: limits, secrets on disk and config errors.
@pytest.mark.parametrize("limit", [0, -1])
def test_history_refuses_a_limit_below_one(ark_server, limit):
    result = ark_server.call("history", limit=limit)

    assert result.is_error
    assert "limit" in text_of(result)


def test_token_file_is_made_owner_only(tmp_path, monkeypatch):
    from ark_core import init

    modes = []
    monkeypatch.setattr(os, "chmod", lambda path, mode, **kw: modes.append((str(path), mode)))

    init._ensure_token(tmp_path / ".env")

    assert modes == [(str(tmp_path / ".env"), 0o600)]


@pytest.mark.parametrize("config", [
    None,
    'vault = "."\n[core]\nlisten = "not-a-port"\n',
    '[core]\nlisten = "127.0.0.1:8650"\n',
    'vault = "."\n[core\n',
])
def test_bad_config_exits_with_a_message_not_a_traceback(tmp_path, config):
    if config is not None:
        (tmp_path / "ark.toml").write_text(config, encoding="utf-8")

    run = subprocess.run(
        [sys.executable, "-m", "ark_core", "serve"], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=60
    )

    assert run.returncode != 0
    assert run.stderr.startswith("ark: ")
    assert "Traceback" not in run.stderr
