"""`ark init`: prepare a vault for first use. Safe to run again; never overwrites anything."""

import os
import secrets
from pathlib import Path

from ark_core import proc

TOKEN_KEY = "ARK_TOKEN"
MINIMAL_CONFIG = 'vault = "."\nreadonly = ["raw/"]\n\n[core]\nextensions = ["ark-bili", "ark-article"]\n'


def init_vault(vault: Path) -> None:
    if not (vault / ".git").exists():
        proc.run(["git", "init", "-q"], cwd=vault, check=True)
    _ensure_token(vault / ".env")
    _ensure_ignored(vault / ".gitignore", [".ark/", ".env"])
    config = vault / "ark.toml"
    if not config.exists():
        config.write_text(MINIMAL_CONFIG, encoding="utf-8", newline="\n")


def read_token(env_file: Path) -> str | None:
    if not env_file.exists():
        return None
    for line in env_file.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == TOKEN_KEY and value.strip():
            return value.strip()
    return None


def load_env(env_file: Path) -> None:
    """Put the `KEY=value` lines of `env_file` into the process environment; variables already set win."""
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if sep and key:
            os.environ.setdefault(key, value.strip("\"'"))


def _ensure_token(env_file: Path) -> None:
    if read_token(env_file) is not None:
        return
    existing = env_file.read_text(encoding="utf-8") if env_file.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    env_file.write_text(f"{existing}{TOKEN_KEY}={secrets.token_urlsafe(32)}\n", encoding="utf-8", newline="\n")
    try:
        os.chmod(env_file, 0o600)  # the token is a credential; best effort, Windows ignores most mode bits
    except OSError:
        pass


def _ensure_ignored(gitignore: Path, entries: list[str]) -> None:
    text = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    present = set(text.splitlines())
    missing = [e for e in entries if e not in present]
    if not missing:
        return
    if text and not text.endswith("\n"):
        text += "\n"
    gitignore.write_text(text + "".join(f"{e}\n" for e in missing), encoding="utf-8", newline="\n")
