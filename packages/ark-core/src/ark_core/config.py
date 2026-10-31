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


def load_config(path: Path) -> Config:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    core = data.get("core", {})
    host, _, port = core.get("listen", DEFAULT_LISTEN).rpartition(":")
    vault = (path.parent / data["vault"]).resolve()
    return Config(
        vault=vault,
        readonly=tuple(data.get("readonly", ["raw/"])),
        host=host,
        port=int(port),
        token=read_token(vault / ".env"),
        allowed_hosts=tuple(core.get("allowed_hosts", ())),
    )
