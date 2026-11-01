"""The upstream root override and the env file. Read once at startup; never written back."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

ROOT_ENV = "ARK_ARTICLE_UPSTREAM"  # test-only: fetch every article from this root instead of its own site


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    # None means the real site of each link.
    root: str | None


def load_settings(env_file: Path | None, environ: Mapping[str, str]) -> Settings:
    """Articles are public pages, so the env file holds no keys yet. It is still read at
    startup so that a wrong path fails the same way as in ark-bili."""
    if env_file is not None:
        try:
            env_file.read_text(encoding="utf-8")
        except OSError as e:
            raise ConfigError(f"cannot read env file {env_file}: {e.strerror}") from e
    root = environ.get(ROOT_ENV)
    return Settings(root=root.rstrip("/") if root else None)
