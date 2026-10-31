"""The `links` tool: outgoing links and backlinks of a note.

Link forms understood: `[[wikilink]]` and `[text](markdown/link.md)`. Links inside
code fences and inline code are not links.
"""

import json
import os
import re
from pathlib import Path, PurePosixPath

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core.config import Config
from ark_core.paths import PathGuardError, resolve_in_vault

_TOKEN = re.compile(
    r"""
    (?P<code>^[ ]{0,3}(?P<fence>`{3,}|~{3,}).*?(?:^[ ]{0,3}(?P=fence)[`~]*[ \t]*$|\Z)  # fenced block
        |`+[^`]+?`+)                                                                      # inline code
    |(?P<wiki>!?\[\[(?P<wtarget>[^\]|#\\\n]*)(?P<wfrag>\#[^\]|\\\n]*)?(?P<walias>\\?\|[^\]\n]*)?\]\])
    """,
    re.VERBOSE | re.MULTILINE | re.DOTALL,
)


def list_notes(vault: Path) -> list[str]:
    """Vault-relative posix paths of every `.md` note, skipping hidden directories."""
    root = vault.resolve()
    notes = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        rel_dir = Path(dirpath).relative_to(root)
        notes += [(rel_dir / f).as_posix() for f in filenames if f.endswith(".md")]
    return sorted(notes)


def read_text(vault: Path, rel: str) -> str:
    return (vault.resolve() / rel).read_bytes().decode("utf-8", errors="surrogateescape")


class Index:
    """The set of notes in the vault, able to resolve a link target to one of them."""

    def __init__(self, notes: list[str]):
        self.notes = set(notes)
        self._by_stem: dict[str, list[str]] = {}
        for note in notes:
            self._by_stem.setdefault(PurePosixPath(note).stem, []).append(note)

    def resolve_wikilink(self, source: str, target: str) -> str | None:
        """Note that `[[target]]` written in `source` points to, or None.

        `target` matches a note whose path, without `.md`, equals it or ends with
        `/<target>`. An exact vault-relative match wins; otherwise the match nearest
        to `source` (longest shared directory prefix, then shortest path, then
        alphabetical) is taken.
        """
        target = target.strip().removesuffix(".md").strip("/")
        if not target:
            return None
        if f"{target}.md" in self.notes:
            return f"{target}.md"
        stem = target.rsplit("/", 1)[-1]
        suffix = f"/{target}.md"
        candidates = [n for n in self._by_stem.get(stem, []) if n.endswith(suffix)]
        if not candidates:
            return None
        source_dir = PurePosixPath(source).parent.parts
        return min(candidates, key=lambda n: (-_shared_prefix(source_dir, PurePosixPath(n).parent.parts), len(n), n))


def _shared_prefix(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    count = 0
    for x, y in zip(a, b):
        if x != y:
            break
        count += 1
    return count


def _resolve(index: Index, source: str, match: re.Match) -> str | None:
    """The note a regex match links to, or None when it is code or links nowhere."""
    if match["wiki"]:
        return index.resolve_wikilink(source, match["wtarget"])
    return None


def outgoing(index: Index, source: str, text: str) -> set[str]:
    targets = (_resolve(index, source, m) for m in _TOKEN.finditer(text))
    return {t for t in targets if t}


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool()
    def links(path: str) -> str:
        """Outgoing links and backlinks of a note, as JSON `{"outgoing": [...], "backlinks": [...]}` of vault-relative paths."""
        try:
            resolve_in_vault(config.vault, path)
        except PathGuardError as e:
            raise ToolError(str(e)) from e
        notes = list_notes(config.vault)
        index = Index(notes)
        rel = resolve_in_vault(config.vault, path).relative_to(config.vault.resolve()).as_posix()
        if rel not in index.notes:
            raise ToolError(f"note not found: {path}")
        result_out = sorted(outgoing(index, rel, read_text(config.vault, rel)))
        backlinks = sorted(n for n in notes if rel in outgoing(index, n, read_text(config.vault, n)))
        return json.dumps({"outgoing": result_out, "backlinks": backlinks}, ensure_ascii=False)
