"""Regressions from the M2B final review, observed through the `ark` CLI surface."""

import sys

import pytest

from ark_core import cli


def write_config(tmp_path):
    (tmp_path / "ark.toml").write_text('vault = "."\n[core]\nlisten = "127.0.0.1:8650"\n',
                                       encoding="utf-8")
    return tmp_path / "ark.toml"


def test_ark_plugins_without_the_agent_package_exits_with_a_message_not_a_traceback(
    tmp_path, monkeypatch
):
    """`ark plugins` needs ark-agent; without it the command says so and exits cleanly.

    ark-core ships without ark-agent in some installs, and the CLI is the entry those
    installs still have: a bare ImportError traceback tells the user nothing. Setting the
    module to `None` in `sys.modules` makes the import raise ImportError exactly as a
    missing package would.
    """
    config = write_config(tmp_path)
    monkeypatch.setitem(sys.modules, "ark_agent.plugins", None)

    with pytest.raises(SystemExit) as exit_info:
        cli.main(["plugins", "--config", str(config)])

    assert "ark-agent" in str(exit_info.value)


def test_ark_plugins_lists_the_trust_notice_and_discovered_plugins(tmp_path, capsys):
    """With ark-agent installed, `ark plugins` answers the trust notice and one line per
    discovered plugin (none here, so only the notice)."""
    config = write_config(tmp_path)

    cli.main(["plugins", "--config", str(config)])

    out = capsys.readouterr().out
    assert "Enabled plugins run with Ark's process permissions" in out
