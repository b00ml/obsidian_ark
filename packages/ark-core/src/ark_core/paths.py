"""Path guard. Every tool that takes a path from a caller resolves it through here."""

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
