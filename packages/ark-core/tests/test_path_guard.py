"""The path guard, observed through `read` (the only tool in ticket 01).

A secret file sits beside the vault; no escape route may return it.
"""

import pytest

SECRET = "机密内容"


@pytest.fixture
def secret(ark_server):
    path = ark_server.vault.parent / "secret.md"
    path.write_text(SECRET, encoding="utf-8")
    return path


def assert_rejected(result):
    assert result.is_error
    assert SECRET not in str(result.content)


def test_dotdot_escape_is_rejected(ark_server, secret):
    assert_rejected(ark_server.call("read", path="../secret.md"))


def test_dotdot_escape_hidden_inside_a_subpath_is_rejected(ark_server, secret):
    assert_rejected(ark_server.call("read", path="笔记/../../secret.md"))


def test_absolute_path_to_a_file_outside_the_vault_is_rejected(ark_server, secret):
    assert_rejected(ark_server.call("read", path=str(secret)))


def test_absolute_path_to_a_file_inside_the_vault_is_rejected(ark_server):
    inside = ark_server.vault / "收件箱.md"

    result = ark_server.call("read", path=str(inside))

    assert result.is_error


def test_leading_slash_is_rejected(ark_server):
    assert ark_server.call("read", path="/收件箱.md").is_error


def test_symlink_pointing_outside_the_vault_is_rejected(ark_server, secret):
    link = ark_server.vault / "链接.md"
    try:
        link.symlink_to(secret)
    except OSError:
        pytest.skip("cannot create symlinks on this machine")

    assert_rejected(ark_server.call("read", path="链接.md"))


def test_rejected_reads_leave_the_vault_unchanged(ark_server, secret):
    before = {p: p.read_bytes() for p in ark_server.vault.rglob("*") if p.is_file() and ".git" not in p.parts}

    ark_server.call("read", path="../secret.md")
    ark_server.call("read", path="/收件箱.md")

    after = {p: p.read_bytes() for p in ark_server.vault.rglob("*") if p.is_file() and ".git" not in p.parts}
    assert after == before


def test_rejection_explains_why(ark_server, secret):
    result = ark_server.call("read", path="../secret.md")

    assert "vault" in result.content[0].text
