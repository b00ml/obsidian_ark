"""Search index: one SQLite FTS5 table at `<vault>/.ark/index.db`.

The index is a derived artifact. It is synced from the vault by file mtime before every
search, and rebuilt from scratch when the file is missing or its schema version changes.

Tokenization is the part that decides whether Chinese retrieval works at all. FTS5's trigram
tokenizer only serves terms of three or more characters, so every two-character Chinese term
fell back to an unordered `LIKE` scan. A CJK run is therefore indexed as its single characters
*and* its adjacent two-character pairs, interleaved (`记 记忆 忆 忆断 断 断点 点`), which lets a
query term be matched as an exact phrase of that stream while still making a bare two-character
term an ordinary indexed lookup. Latin words and numbers stay whole lowercase words, and a path
is tokenized with the same rules, so Chinese folder and file names are searchable as words.

The four signals a note carries are indexed as four separate columns — title, tags, path, body —
and scored with weighted BM25. A query runs in two stages: every term must match (`AND`), and
when that yields fewer hits than asked for, partial matches fill in, ordered by how many distinct
terms they matched and then by score.
"""

import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import TypedDict

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core import contract, links
from ark_core.config import Config
from ark_core.paths import PathGuardError, resolve_in_vault

SNIPPET_RADIUS = 40
SCHEMA = 2  # bump to make every existing index rebuild itself on the next query
CJK = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af"
INLINE_TAG = re.compile(r"(?:^|\s)#([\w/-]+)")
_WORD = re.compile(f"[{CJK}]+|[A-Za-z0-9_]+")

#: Column weights, in the order the columns are declared after the five stored ones.
#: `title` outranks `tags`, `tags` outrank `path`, and all of them outrank the body: a term in
#: the title names the note, a term mentioned once in a body line does not.
#:
#: The values come from a sweep over *field collisions* - a title/tag/path mention competing with
#: a body that repeats the same term many times. The 36-case retrieval set cannot settle them: it
#: is saturated by tokenization alone and every weighting scores 1.000/0.986 on it. On the
#: collisions, `6,5,3,1` let the repeated body win in two of three scenarios, and `20,10,5,1` is
#: the smallest weighting that wins all three - a body that repeats a term must not outrank a note
#: whose title, tag or path *names* it.
WEIGHT_NAMES = ("title", "tags", "path", "body")
DEFAULT_WEIGHTS = {"title": 20.0, "tags": 10.0, "path": 5.0, "body": 1.0}

#: How far the one-hop neighbourhood reaches: the top hits that carry pointers, and how many
#: pointers each of them carries (outgoing links first, then backlinks).
DEFAULT_RELATED = (5, 5)


def weights() -> dict[str, float]:
    """The active column weights: the defaults, overridden by `ARK_SEARCH_WEIGHTS` when set.

    The override exists so a weight sweep can rerun the offline benchmark unchanged; the
    defaults are the values the sweep settled on.
    """
    active = dict(DEFAULT_WEIGHTS)
    raw = os.environ.get("ARK_SEARCH_WEIGHTS", "")
    given = [part.strip() for part in raw.split(",") if part.strip()]
    if len(given) != len(WEIGHT_NAMES):
        return active
    try:
        active = {name: float(value) for name, value in zip(WEIGHT_NAMES, given)}
    except ValueError:
        return dict(DEFAULT_WEIGHTS)
    return active


def related_scope() -> tuple[int, int]:
    """`(hits carrying pointers, pointers per hit)`, overridable by `ARK_SEARCH_RELATED`."""
    raw = os.environ.get("ARK_SEARCH_RELATED", "")
    given = [part.strip() for part in raw.split(",") if part.strip()]
    if len(given) != 2:
        return DEFAULT_RELATED
    try:
        top_k, per_hit = (int(value) for value in given)
    except ValueError:
        return DEFAULT_RELATED
    return (max(0, top_k), max(0, per_hit))


class Related(TypedDict):
    path: str
    title: str
    direction: str  # "out" (this note links to it) or "in" (it links to this note)


class Hit(TypedDict):
    path: str
    title: str
    snippet: str
    line: int
    related_links: list[Related]


def tokens(text: str) -> list[str]:
    """The index terms of `text`: CJK unigrams interleaved with adjacent bigrams, plus words."""
    out: list[str] = []
    for word in _WORD.findall(text):
        if not _is_cjk(word[0]):
            out.append(word.lower())
            continue
        for i, char in enumerate(word):
            out.append(char)
            if i + 1 < len(word):
                out.append(word[i : i + 2])
    return out


def query_terms(query: str) -> list[list[str]]:
    """Each whitespace-separated word of the query as the phrase of tokens it must match."""
    return [found for word in query.split() if (found := tokens(word))]


def _is_cjk(char: str) -> bool:
    return any(start <= char <= end for start, end in _CJK_RANGES)


_CJK_RANGES = (("\u3040", "\u30ff"), ("\u3400", "\u4dbf"), ("\u4e00", "\u9fff"),
               ("\uf900", "\ufaff"), ("\uac00", "\ud7af"))


def connect(vault: Path, *, timeout: float = 5.0) -> sqlite3.Connection:
    """Open the derived index at `<vault>/.ark/index.db`, (re)creating its tables.

    Both the notes table and the memory table live here, so one schema version governs the
    file: a version bump drops and re-creates both, and the next query rebuilds each from the
    Markdown it came from. A deleted file lands on the same path, so "delete the index" and
    "upgrade the index" are one code path.
    """
    (vault / ".ark").mkdir(exist_ok=True)
    db = sqlite3.connect(vault / ".ark" / "index.db", timeout=timeout)
    if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA:
        for table in ("notes", "memories", "edges"):
            db.execute(f"DROP TABLE IF EXISTS {table}")
        db.execute(f"PRAGMA user_version = {SCHEMA}")
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS notes USING fts5("
        "path UNINDEXED, title UNINDEXED, tags UNINDEXED, mtime UNINDEXED, body UNINDEXED, "
        "f_title, f_tags, f_path, f_body, tokenize='unicode61')"
    )
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS memories USING fts5("
        "id UNINDEXED, kind UNINDEXED, status UNINDEXED, updated UNINDEXED, content UNINDEXED, "
        "f_body, tokenize='unicode61')"
    )
    db.execute("CREATE TABLE IF NOT EXISTS edges(source TEXT NOT NULL, target TEXT NOT NULL)")
    db.execute("CREATE INDEX IF NOT EXISTS edges_source ON edges(source)")
    db.execute("CREATE INDEX IF NOT EXISTS edges_target ON edges(target)")
    return db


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
                hits = self._query(db, query, limit, under, [_norm_tag(t) for t in tags])
                self._attach_related(db, hits)
                return hits
            finally:
                db.close()

    def _connect(self) -> sqlite3.Connection:
        return connect(self.vault)

    def _sync(self, db: sqlite3.Connection) -> None:
        known = {path: (rowid, mtime) for rowid, path, mtime in db.execute("SELECT rowid, path, mtime FROM notes")}
        seen, changed, removed, stamps = set(), [], set(known), {}
        for path, mtime in self._scan():
            seen.add(path)
            removed.discard(path)
            stamps[path] = mtime
            if path in known and known[path][1] == mtime:
                continue
            changed.append(path)
        added = [path for path in changed if path not in known]
        texts: dict[str, str] = {}
        for path in changed:
            try:
                texts[path] = (self.vault / path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue  # unreadable now; it keeps whatever the index last knew
        link_index = links.Index(sorted(seen))
        for path in changed:
            if path not in texts:
                continue
            if path in known:
                db.execute("DELETE FROM notes WHERE rowid = ?", (known[path][0],))
                db.execute("DELETE FROM edges WHERE source = ?", (path,))
            # Store the stamp just scanned, not the one the index held: writing the old value back
            # made every note look changed forever, so each search re-read and re-inserted the vault.
            self._insert_note(db, path, stamps[path], texts[path])
            self._put_edges(db, path, link_index, texts[path])
        for path in removed:
            db.execute("DELETE FROM notes WHERE rowid = ?", (known[path][0],))
            db.execute("DELETE FROM edges WHERE source = ? OR target = ?", (path, path))
        if added or removed:
            # A note appearing or vanishing changes what existing `[[links]]` resolve to.
            db.execute("DELETE FROM edges")
            for path in sorted(seen):
                text = texts.get(path) or self._read(path)
                if text is not None:
                    self._put_edges(db, path, link_index, text)
        db.commit()

    def _read(self, path: str) -> str | None:
        try:
            return (self.vault / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def _insert_note(self, db: sqlite3.Connection, path: str, mtime: int, text: str) -> None:
        title, note_tags = _title(path, text), " ".join(_tags(text))
        db.execute(
            "INSERT INTO notes(path, title, tags, mtime, body, f_title, f_tags, f_path, f_body) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (path, title, note_tags, mtime, text,
             " ".join(tokens(title)), " ".join(tokens(note_tags)),
             " ".join(tokens(path.removesuffix(".md"))), " ".join(tokens(text))),
        )

    def _put_edges(self, db: sqlite3.Connection, path: str, link_index: links.Index, text: str) -> None:
        for target in sorted(links.outgoing(link_index, path, text)):
            if target != path:
                db.execute("INSERT INTO edges(source, target) VALUES (?, ?)", (path, target))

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
        terms = query_terms(query)
        if not terms:
            return []
        active = weights()
        score = "bm25(notes, 0, 0, 0, 0, 0, ?, ?, ?, ?)"
        ordered = [active[name] for name in WEIGHT_NAMES]
        matched: dict[str, list] = {}  # path -> [rowid, title, body, terms hit, summed score]
        scope, scope_params = _scope(under, tags)
        for term in terms:
            rows = db.execute(
                f"SELECT rowid, path, title, body, -{score} FROM notes "
                f"WHERE notes MATCH ?{' AND ' if scope else ''}{scope}",
                (*ordered, _phrase(term), *scope_params),
            )
            for rowid, path, title, body, gained in rows:
                entry = matched.setdefault(path, [rowid, title, body, 0, 0.0])
                entry[3] += 1
                entry[4] += gained
        everything = list(matched.items())
        exact = [(path, e) for path, e in everything if e[3] == len(terms)]
        if len(exact) >= limit:
            everything = exact
        everything.sort(key=lambda item: (-item[1][3], -item[1][4], item[0]))
        raw_terms = [t.lower() for t in query.split()]
        return [_hit(path, e[1], e[2], raw_terms) for path, e in everything[:limit]]

    def _attach_related(self, db, hits: list[Hit]) -> None:
        top_k, per_hit = related_scope()
        if not hits or not per_hit:
            return
        taken = {hit["path"] for hit in hits}
        wanted = [hit["path"] for hit in hits[:top_k]]
        for hit in hits:
            hit["related_links"] = [] if hit["path"] not in wanted else self._related(db, hit["path"], taken, per_hit)

    def _related(self, db, path: str, taken: set[str], limit: int) -> list[Related]:
        found: list[tuple[str, str]] = []
        for direction, query in (
            ("out", "SELECT target FROM edges WHERE source = ? ORDER BY target"),
            ("in", "SELECT source FROM edges WHERE target = ? ORDER BY source"),
        ):
            for (other,) in db.execute(query, (path,)):
                if other in taken or any(other == seen for seen, _ in found):
                    continue
                found.append((other, direction))
        titled = _titles(db, [other for other, _ in found])
        return [Related(path=other, title=titled.get(other, Path(other).stem), direction=way)
                for other, way in found[:limit]]

def _scope(under: str, tags: list[str]) -> tuple[str, list]:
    """The path and tag conditions every query stage shares, and their parameters."""
    where, params = [], []
    if under:
        where.append("(path = ? OR instr(path, ?) = 1)")
        params += [under, under + "/"]
    for tag in tags:
        where.append("instr(' ' || tags || ' ', ?) > 0")
        params.append(f" {tag} ")
    return " AND ".join(where), params


def _phrase(term: list[str]) -> str:
    """One query word as the exact phrase of its tokens, so a CJK run must appear intact."""
    return '"' + " ".join(term).replace('"', '""') + '"'


def _titles(db, paths: list[str]) -> dict[str, str]:
    if not paths:
        return {}
    holes = ", ".join("?" * len(paths))
    return dict(db.execute(f"SELECT path, title FROM notes WHERE path IN ({holes})", paths))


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
    number, text = 1, lines[0] if lines else ""
    for i, line in enumerate(lines, start=1):
        if any(t in line.lower() for t in terms):
            number, text = i, line
            break
    at = min((p for p in (text.lower().find(t) for t in terms) if p >= 0), default=0)
    start = max(0, at - SNIPPET_RADIUS)
    snippet = text[start : at + SNIPPET_RADIUS].strip()
    return Hit(path=path, title=title, snippet=snippet, line=number, related_links=[])


def register(mcp: MCPServer, config: Config) -> None:
    index = Index(config.vault)

    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def search(
        query: str, path: str | None = None, tags: list[str] | None = None, limit: int = 10
    ) -> list[Hit]:
        """Find notes by their own text and metadata. This is the vault; memory lives elsewhere.

        Chinese and Latin words both work, one or two characters included, and a title, tag or
        path hit outranks a body mention. Every word of `query` is required; when that returns
        fewer than `limit` notes, notes matching only some words fill in, best match first.
        `path` limits to a directory or note, `tags` to notes carrying all of them.
        Each hit has the note's path, title, a snippet and the 1-based line, plus `related_links`:
        up to a few one-hop outgoing and backlink pointers (path, title, direction) for the top
        hits, excluding notes already in the results. Read those notes with `read` when needed.
        """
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
