"""Path guard. Every tool that takes a path from a caller resolves it through here."""

from collections.abc import Iterable
from pathlib import Path, PurePath


class PathGuardError(ValueError):
    """The path is not a plain vault-relative path inside the vault."""


def resolve_in_vault(vault: Path, path: str) -> Path:
    """Return the absolute location of a vault-relative `path`, or raise PathGuardError."""
    if PurePath(path).anchor:
        raise PathGuardError(f"absolute paths are not allowed: {path}")
    root = vault.resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root):
        raise PathGuardError(f"path escapes the vault: {path}")
    return target


def resolve_for_write(vault: Path, path: str, readonly: Iterable[str]) -> Path:
    """Like `resolve_in_vault`, but also refuse anything inside a readonly directory."""
    target = resolve_in_vault(vault, path)
    root = vault.resolve()
    for directory in readonly:
        if target.is_relative_to((root / directory).resolve()):
            raise PathGuardError(f"read-only directory, writes are not allowed: {directory}")
    return target
