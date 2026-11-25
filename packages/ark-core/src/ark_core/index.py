"""Search index: one SQLite FTS5 (trigram) table at `<vault>/.ark/index.db`.

The index is a derived artifact. It is synced from the vault by file mtime before every
search, and rebuilt from scratch when the file is missing.
"""

import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import TypedDict

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core import contract
from ark_core.config import Config
from ark_core.paths import PathGuardError, resolve_in_vault

SNIPPET_RADIUS = 40
TRIGRAM_MIN = 3
INLINE_TAG = re.compile(r"(?:^|\s)#([\w/-]+)")


class Hit(TypedDict):
    path: str
    title: str
    snippet: str
    line: int


class Index:
    def __init__(self, vault: Path):
        self.vault = vault
        self.db_path = vault / ".ark" / "index.db"
        self._lock = threading.Lock()

    def sync(self) -> None:
        """Bring the index up to date with the vault, creating it if it is missing."""
        with self._lock:
            db = self._connect()
            try:
                self._sync(db)
            finally:
                db.close()

    def search(self, query: str, limit: int, under: str = "", tags: list[str] = ()) -> list[Hit]:
        """`under` is a vault-relative note or directory ("" = whole vault); `tags` must all match."""
        self.sync()
        with self._lock:
            db = self._connect()
            try:
                return self._query(db, query, limit, under, [_norm_tag(t) for t in tags])
            finally:
                db.close()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(exist_ok=True)
        db = sqlite3.connect(self.db_path)
        db.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS notes USING fts5("
            "path UNINDEXED, title UNINDEXED, tags UNINDEXED, mtime UNINDEXED, body, tokenize='trigram')"
        )
        return db

    def _sync(self, db: sqlite3.Connection) -> None:
        known = {path: (rowid, mtime) for rowid, path, mtime in db.execute("SELECT rowid, path, mtime FROM notes")}
        seen = set()
        for path, mtime in self._scan():
            seen.add(path)
            if path in known and known[path][1] == mtime:
                continue
            try:
                text = (self.vault / path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if path in known:
                db.execute("DELETE FROM notes WHERE rowid = ?", (known[path][0],))
            db.execute(
                "INSERT INTO notes(path, title, tags, mtime, body) VALUES (?, ?, ?, ?, ?)",
                (path, _title(path, text), " ".join(_tags(text)), mtime, text),
            )
        for path, (rowid, _) in known.items():
            if path not in seen:
                db.execute("DELETE FROM notes WHERE rowid = ?", (rowid,))
        db.commit()

    def _scan(self):
        """Yield (vault-relative posix path, mtime_ns) for every indexable note."""
        for dirpath, dirnames, filenames in os.walk(self.vault):
            at_root = Path(dirpath) == self.vault
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and not (at_root and d == "ark")]
            for name in filenames:
                if name.endswith(".md"):
                    full = Path(dirpath) / name
                    if full.is_symlink() and not full.resolve().is_relative_to(self.vault.resolve()):
                        continue  # a link to a file outside the vault is not part of it
                    try:
                        mtime = full.stat().st_mtime_ns
                    except OSError:
                        continue
                    yield full.relative_to(self.vault).as_posix(), mtime

    def _query(self, db, query: str, limit: int, under: str, tags: list[str]) -> list[Hit]:
        terms = query.split()
        # The trigram index only serves terms of 3+ characters; shorter ones scan with LIKE.
        long_terms = [t for t in terms if len(t) >= TRIGRAM_MIN]
        short_terms = [t for t in terms if len(t) < TRIGRAM_MIN]
        where, params = [], []
        if long_terms:
            where.append("notes MATCH ?")
            params.append(" AND ".join('"' + t.replace('"', '""') + '"' for t in long_terms))
        for t in short_terms:
            where.append("body LIKE ? ESCAPE '\\'")
            params.append("%" + t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        if under:
            where.append("(path = ? OR instr(path, ?) = 1)")
            params += [under, under + "/"]
        for tag in tags:
            where.append("instr(' ' || tags || ' ', ?) > 0")
            params.append(f" {tag} ")
        order = "rank" if long_terms else "path"
        rows = db.execute(
            f"SELECT path, title, body FROM notes WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?",
            (*params, limit),
        )
        return [_hit(path, title, body, terms) for path, title, body in rows]


def _title(path: str, text: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return Path(path).stem


def _norm_tag(tag: str) -> str:
    return tag.strip().lstrip("#").lower()


def _tags(text: str) -> list[str]:
    """Tags from the frontmatter `tags:` property (inline or block list) and inline `#tags`."""
    found: list[str] = []
    body = text
    if text.startswith("---\n") and (end := text.find("\n---", 4)) != -1:
        body = text[end + 4 :]
        block = False
        for line in text[4:end].splitlines():
            if line.startswith("tags:"):
                value = line[5:].strip().strip("[]")
                found += [t for t in re.split(r"[,\s]+", value) if t]
                block = not value
            elif block and line.lstrip().startswith("- "):
                found.append(line.lstrip()[2:].strip())
            elif not line.startswith((" ", "\t")):
                block = False
    found += [t for t in INLINE_TAG.findall(body) if not t.isdigit()]
    return sorted({n for t in found if (n := _norm_tag(t))})


def _hit(path: str, title: str, body: str, terms: list[str]) -> Hit:
    lines = body.splitlines()
    lowered = [t.lower() for t in terms]
    number, text = 1, lines[0] if lines else ""
    for i, line in enumerate(lines, start=1):
        if any(t in line.lower() for t in lowered):
            number, text = i, line
            break
    at = min((p for p in (text.lower().find(t) for t in lowered) if p >= 0), default=0)
    start = max(0, at - SNIPPET_RADIUS)
    snippet = text[start : at + SNIPPET_RADIUS].strip()
    return Hit(path=path, title=title, snippet=snippet, line=number)


def register(mcp: MCPServer, config: Config) -> None:
    index = Index(config.vault)

    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def search(
        query: str, path: str | None = None, tags: list[str] | None = None, limit: int = 10
    ) -> list[Hit]:
        """Search notes; words are ANDed. `path` limits to a directory or note, `tags` to notes
        carrying all of them. Each hit has the note's path, title, a snippet and the 1-based line."""
        if not query.strip():
            raise ToolError("query is empty")
        under = ""
        if path:
            try:
                target = resolve_in_vault(config.vault, path)
            except PathGuardError as e:
                raise ToolError(str(e)) from e
            under = target.relative_to(config.vault.resolve()).as_posix().removesuffix(".")
        return index.search(query, limit, under, tags or [])
