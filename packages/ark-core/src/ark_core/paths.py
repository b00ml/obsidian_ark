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
    # Judge the resolved location, so `./`, `..` and symlinks cannot reach Ark's own files.
    parts = target.relative_to(root).parts
    if any(part.startswith(".") for part in parts):
        raise PathGuardError(f"hidden files and directories are not available: {path}")
    if parts and parts[0].casefold() in ("ark", "ark.toml"):
        raise PathGuardError(f"Ark's own config and state are not available: {path}")
    return target


def resolve_for_write(vault: Path, path: str, readonly: Iterable[str]) -> Path:
    """Like `resolve_in_vault`, but also refuse non-Markdown files and readonly directories."""
    target = resolve_in_vault(vault, path)
    if target.suffix.lower() != ".md":
        raise PathGuardError(f"only Markdown notes (.md) can be written: {path}")
    root = vault.resolve()
    # Compare case-insensitively: on macOS and Windows `RAW/` is the same directory as `raw/`.
    target_parts = [part.casefold() for part in target.parts]
    for directory in readonly:
        protected = [part.casefold() for part in (root / directory).resolve().parts]
        if target_parts[: len(protected)] == protected:
            raise PathGuardError(f"read-only directory, writes are not allowed: {directory}")
    return target
