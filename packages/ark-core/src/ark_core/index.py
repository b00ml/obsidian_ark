"""Search index: one SQLite FTS5 (trigram) table at `<vault>/.ark/index.db`.

The index is a derived artifact. It is synced from the vault by file mtime before every
search, and rebuilt from scratch when the file is missing.
"""

import os
import sqlite3
import threading
from pathlib import Path
from typing import TypedDict

from mcp.server.mcpserver import MCPServer

from ark_core.config import Config

SNIPPET_RADIUS = 40
TRIGRAM_MIN = 3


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

    def search(self, query: str, limit: int) -> list[Hit]:
        self.sync()
        with self._lock:
            db = self._connect()
            try:
                return self._query(db, query, limit)
            finally:
                db.close()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(exist_ok=True)
        db = sqlite3.connect(self.db_path)
        db.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS notes USING fts5("
            "path UNINDEXED, title UNINDEXED, mtime UNINDEXED, body, tokenize='trigram')"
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
                "INSERT INTO notes(path, title, mtime, body) VALUES (?, ?, ?, ?)",
                (path, _title(path, text), mtime, text),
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
                    try:
                        mtime = full.stat().st_mtime_ns
                    except OSError:
                        continue
                    yield full.relative_to(self.vault).as_posix(), mtime

    def _query(self, db: sqlite3.Connection, query: str, limit: int) -> list[Hit]:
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
    index.sync()

    @mcp.tool()
    def search(query: str, limit: int = 10) -> list[Hit]:
        """Search notes. Each hit has the note's path, title, a snippet and the 1-based line."""
        return index.search(query, limit)
