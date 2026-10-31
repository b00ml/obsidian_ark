"""`ark.toml` loading."""

import tomllib
from dataclasses import dataclass
from pathlib import Path

from ark_core.init import read_token

DEFAULT_LISTEN = "127.0.0.1:8650"


@dataclass(frozen=True)
class Config:
    vault: Path
    readonly: tuple[str, ...]
    host: str
    port: int
    token: str | None = None
    allowed_hosts: tuple[str, ...] = ()


class ConfigError(Exception):
    """`ark.toml` is missing or unusable; the message says what to fix."""


def load_config(path: Path) -> Config:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"no config at {path}; run `ark init` in the vault first") from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"cannot read {path}: {e}") from e
    core = data.get("core", {})
    listen = core.get("listen", DEFAULT_LISTEN)
    host, _, port = str(listen).rpartition(":")
    if not host or not port.isdecimal() or not 0 < int(port) < 65536:
        raise ConfigError(f"{path}: [core] listen must look like 127.0.0.1:8650, got {listen!r}")
    if not isinstance(data.get("vault"), str):
        raise ConfigError(f'{path}: set `vault = "."` (the vault directory, relative to this file)')
    vault = (path.parent / data["vault"]).resolve()
    return Config(
        vault=vault,
        readonly=tuple(data.get("readonly", ["raw/"])),
        host=host,
        port=int(port),
        token=read_token(vault / ".env"),
        allowed_hosts=tuple(core.get("allowed_hosts", ())),
    )
