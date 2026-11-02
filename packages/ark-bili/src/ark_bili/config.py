"""Credentials and the upstream root. Read once at startup; never written back."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_ROOT = "https://api.bilibili.com"
ROOT_ENV = "ARK_BILI_UPSTREAM"  # test-only override of the Bilibili root address
CREDENTIAL_KEYS = ("BILI_SESSDATA", "BILI_JCT", "BILI_BUVID3")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    sessdata: str | None
    bili_jct: str | None
    buvid3: str | None
    root: str
    # Set only when ROOT_ENV overrides the real address: short links are then fetched from it too.
    root_overridden: bool

    @property
    def has_login(self) -> bool:
        return self.sessdata is not None

    def cookies(self) -> dict[str, str]:
        """The configured credentials under their browser cookie names."""
        pairs = (("SESSDATA", self.sessdata), ("bili_jct", self.bili_jct), ("buvid3", self.buvid3))
        return {name: value for name, value in pairs if value}

    def cookie_header(self) -> str:
        return "; ".join(f"{name}={value}" for name, value in self.cookies().items())


def parse_env_file(text: str) -> dict[str, str]:
    """`KEY=value` lines; blank lines and `#` comments are skipped, one pair of quotes is stripped."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip().removeprefix("export ").strip()] = value
    return values


def load_settings(env_file: Path | None, environ: Mapping[str, str]) -> Settings:
    """With `env_file`, credentials come from that file only; otherwise from `environ`."""
    if env_file is not None:
        try:
            source = parse_env_file(env_file.read_text(encoding="utf-8"))
        except OSError as e:
            raise ConfigError(f"cannot read env file {env_file}: {e.strerror}") from e
    else:
        source = environ
    root = environ.get(ROOT_ENV)
    return Settings(
        sessdata=source.get("BILI_SESSDATA") or None,
        bili_jct=source.get("BILI_JCT") or None,
        buvid3=source.get("BILI_BUVID3") or None,
        root=(root or DEFAULT_ROOT).rstrip("/"),
        root_overridden=bool(root),
    )
