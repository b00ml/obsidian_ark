"""`ark.toml` loading."""

import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_LISTEN = "127.0.0.1:8650"


@dataclass(frozen=True)
class Config:
    vault: Path
    readonly: tuple[str, ...]
    host: str
    port: int


def load_config(path: Path) -> Config:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    host, _, port = data.get("core", {}).get("listen", DEFAULT_LISTEN).rpartition(":")
    return Config(
        vault=(path.parent / data["vault"]).resolve(),
        readonly=tuple(data.get("readonly", ["raw/"])),
        host=host,
        port=int(port),
    )
