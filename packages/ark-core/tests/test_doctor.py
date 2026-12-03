"""`ark doctor`: offline vault/config health, and with `--probe` one live check per model slot.

The tests run the CLI in-process (the repo's way for `ark` subcommands) against a real
temp vault, so they see exactly what a user sees: exit codes, the OK/FAIL/SKIP lines,
and — for the redaction guarantee — nothing that ever spells out a key. Model probes
point at the FakeModel endpoint, never at the network.
"""

import pytest

from ark_core import cli

MARKER_KEY = "sk-doctor-secret-12345"

PROBE_TOML = """[model]
chat = "openai/fake-chat"
chat_api_base = "{api_base}"
fast = "openai/fake-fast"
fallbacks = ["openai/fake-backup"]
"""


def make_vault(tmp_path, model_toml: str = ""):
    """A minimal vault: ark.toml (config only, no serve) plus a .env with token and key."""
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("# note\n", encoding="utf-8")
    (vault / "ark.toml").write_text(
        f'vault = "{vault.as_posix()}"\n\n[core]\nlisten = "127.0.0.1:8650"\n{model_toml}',
        encoding="utf-8",
    )
    (vault / ".env").write_text(f"ARK_TOKEN=test-token\nOPENAI_API_KEY={MARKER_KEY}\n", encoding="utf-8")
    return vault


def doctor(capsys, *args) -> tuple[int | None, str]:
    """Run `ark doctor` in-process; returns (exit code, stdout)."""
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["doctor", *args])
    return excinfo.value.code, capsys.readouterr().out


def with_fake(fake_model, model_toml: str) -> str:
    return model_toml.replace("{api_base}", fake_model.api_base)


# ------------------------------------------------------------------- offline checks

def test_a_healthy_vault_passes_offline(tmp_path, capsys):
    vault = make_vault(tmp_path, '[model]\nchat = "openai/fake-chat"\n\n[budget.agent]\nsession_tokens = 100000\n')

    code, out = doctor(capsys, "--config", str(vault / "ark.toml"))

    assert code == 0, out
    assert "OK" in out
    assert "config" in out and "chat = openai/fake-chat" in out
    assert str(vault) in out
    assert "ARK_TOKEN" in out


def test_a_broken_config_fails_with_the_reason(tmp_path, capsys):
    vault = make_vault(tmp_path, "[model]\nfallbacks = 5\n")

    code, out = doctor(capsys, "--config", str(vault / "ark.toml"))

    assert code == 1
    assert "FAIL" in out
    assert "fallbacks" in out


def test_a_missing_token_fails(tmp_path, capsys):
    vault = make_vault(tmp_path)
    (vault / ".env").write_text("OPENAI_API_KEY=x\n", encoding="utf-8")

    code, out = doctor(capsys, "--config", str(vault / "ark.toml"))

    assert code == 1
    assert "ARK_TOKEN" in out


def test_a_missing_chat_model_warns_but_does_not_fail(tmp_path, capsys):
    vault = make_vault(tmp_path)

    code, out = doctor(capsys, "--config", str(vault / "ark.toml"))

    assert code == 0
    assert "WARN" in out
    assert "INFO  budget" in out
    assert "unlimited" in out
    assert "refuses requests" not in out


def test_an_explicit_config_path_is_respected(tmp_path, capsys, fake_model):
    vault = make_vault(tmp_path)
    other = tmp_path / "other.toml"
    other.write_text(
        f'vault = "{vault.as_posix()}"\n\n[core]\nlisten = "127.0.0.1:8650"\n\n'
        + with_fake(fake_model, '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n'),
        encoding="utf-8",
    )

    code, out = doctor(capsys, "--config", str(other))

    assert code == 0, out
    assert "chat = openai/fake-chat" in out


# ------------------------------------------------------------------------- --probe

def test_probe_reports_ok_for_every_configured_slot(tmp_path, capsys, fake_model):
    vault = make_vault(tmp_path, with_fake(fake_model, PROBE_TOML))

    code, out = doctor(capsys, "--config", str(vault / "ark.toml"), "--probe")

    assert code == 0, out
    assert "chat" in out and "openai/fake-chat" in out
    assert "fast" in out and "openai/fake-fast" in out
    assert "fallback" in out and "openai/fake-backup" in out
    assert "SKIP" in out  # extract and deep are not configured
    # every configured slot was really asked
    asked = {r["body"]["model"] for r in fake_model.requests}
    assert asked == {"fake-chat", "fake-fast", "fake-backup"}


def test_probe_fails_on_an_auth_error_and_says_what_to_do(tmp_path, capsys, fake_model):
    fake_model.status = 401
    vault = make_vault(tmp_path, with_fake(fake_model, PROBE_TOML))

    code, out = doctor(capsys, "--config", str(vault / "ark.toml"), "--probe")

    assert code == 1
    assert "FAIL" in out
    assert "auth" in out
    assert "Key" in out or "key" in out


def test_probe_fails_on_an_unknown_model(tmp_path, capsys, fake_model):
    fake_model.status = 404
    vault = make_vault(tmp_path, with_fake(fake_model, PROBE_TOML))

    code, out = doctor(capsys, "--config", str(vault / "ark.toml"), "--probe")

    assert code == 1
    assert "not_found" in out


def test_probe_names_an_unreachable_endpoint_as_network(tmp_path, capsys):
    vault = make_vault(tmp_path, '[model]\nchat = "openai/fake-chat"\nchat_api_base = "http://127.0.0.1:9/v1"\n')

    code, out = doctor(capsys, "--config", str(vault / "ark.toml"), "--probe")

    assert code == 1
    assert "network" in out


def test_probe_output_never_carries_the_api_key(tmp_path, capsys, fake_model, monkeypatch):
    fake_model.status = 401
    fake_model.echo_auth = True  # the fake echoes the Bearer header into its error message
    vault = make_vault(tmp_path, with_fake(fake_model, PROBE_TOML))
    monkeypatch.setenv("OPENAI_API_KEY", MARKER_KEY)  # the key the probe request would carry

    code, out = doctor(capsys, "--config", str(vault / "ark.toml"), "--probe")

    assert code == 1
    assert MARKER_KEY not in out
    assert "$OPENAI_API_KEY" in out
