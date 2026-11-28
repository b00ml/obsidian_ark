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
from typing import Any, TypedDict

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core import contract, editing, links, notes
from ark_core import config as config_module
from ark_core.config import Config
from ark_core.paths import PathGuardError, resolve_in_vault

SNIPPET_RADIUS = 40
SCHEMA = 3  # bump to make every existing index rebuild itself on the next query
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


#: How far a note's `status` demotes it, as a factor on its raw relevance for *ordering* only.
#:
#: A note is a draft or archived because its author said so, not because it is off-topic: it must
#: give way to a finished note of comparable relevance, and it must still beat one whose only
#: claim is a repeated body mention (a title/tags/path match is worth 5 to 20 times a body match,
#: so a 0.85 demotion can never cross that gap). The reported `score` is the raw relevance, so a
#: caller can re-sort on relevance alone; only `rank` carries the demotion.
DRAFT_FACTOR = 0.85
DRAFT_STATUSES = frozenset({"draft", "archived"})


class Related(TypedDict):
    path: str
    title: str
    direction: str  # "out" (this note links to it) or "in" (it links to this note)


class Hit(TypedDict):
    path: str
    title: str
    snippet: str
    line: int
    summary: str | None
    section: str
    score: float
    rank: int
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
        for table in ("notes", "memories", "edges", "notes_meta", "ai_flags"):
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
    db.execute(
        "CREATE TABLE IF NOT EXISTS notes_meta("
        "path TEXT PRIMARY KEY, mtime INTEGER NOT NULL, content_hash TEXT NOT NULL, "
        "folder TEXT NOT NULL, title TEXT NOT NULL, summary TEXT NOT NULL, status TEXT NOT NULL, "
        "order_pos REAL, frontmatter_json TEXT NOT NULL, tags_json TEXT NOT NULL, "
        "out_degree INTEGER NOT NULL, in_degree INTEGER NOT NULL, parse_error TEXT NOT NULL)"
    )
    db.execute("CREATE INDEX IF NOT EXISTS notes_meta_folder ON notes_meta(folder)")
    db.execute("CREATE INDEX IF NOT EXISTS notes_meta_status ON notes_meta(status)")
    # The `ark_ai` decision per note, remembered against the note's mtime so an unchanged vault is
    # never re-read just to find out that it is still visible.
    db.execute("CREATE TABLE IF NOT EXISTS ai_flags(path TEXT PRIMARY KEY, mtime INTEGER NOT NULL, excluded INTEGER NOT NULL)")
    return db


class Index:
    def __init__(self, vault: Path, excluded: config_module.ExcludeDirs | None = None):
        self.vault = vault
        self.db_path = vault / ".ark" / "index.db"
        self.excluded_dirs = excluded if excluded is not None else config_module.ExcludeDirs()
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

    def notes_meta(self, **filters) -> list[notes.NoteRecord]:
        """Answer one `query_notes` call from the derived `notes_meta` table (see `ark_core.notes`)."""
        self.sync()
        with self._lock:
            db = self._connect()
            try:
                return notes.run(db, **filters)
            finally:
                db.close()

    def _sync(self, db: sqlite3.Connection) -> None:
        known = {path: (rowid, mtime) for rowid, path, mtime in db.execute("SELECT rowid, path, mtime FROM notes")}
        # (mtime, excluded) per note: the *decision* is cached with the stamp, not just the stamp,
        # so an unchanged private note stays out on every later sync instead of being re-included.
        cached = {path: (mtime, bool(excluded)) for path, mtime, excluded in
                  db.execute("SELECT path, mtime, excluded FROM ai_flags")}
        meta_stamps = {path: mtime for path, mtime in db.execute("SELECT path, mtime FROM notes_meta")}
        seen, walked, changed, stamps, texts, digests = set(), set(), [], {}, {}, {}
        for path, mtime in self._walk():
            walked.add(path)
            if self.excluded_dirs.matches(path):
                continue  # decided from the path alone; the file is never opened for a hidden dir
            # A note this sync has to index anyway pays for one read, not two: the same bytes
            # decide `ark_ai`, become the row's text, and hash to its `content_hash`.
            owes_text = path not in known or known[path][1] != mtime or meta_stamps.get(path) != mtime
            remembered = cached.get(path)
            if remembered is not None and remembered[0] == mtime:
                if remembered[1]:
                    continue  # still private: the cached decision holds while the file is unchanged
                if not owes_text:
                    # Visible, unchanged, and its row is intact: it stays in the vault as far as the
                    # index is concerned, so it must be booked as seen or it would look deleted.
                    seen.add(path)
                    stamps[path] = mtime
                    continue
            # Everything below writes or refreshes a row, so it needs the note's own bytes: the
            # same read decides `ark_ai`, becomes the row's text and hashes to its `content_hash`.
            # A cached "visible" decision alone is not enough here - the row may be missing (a
            # dropped table, the first sync after a schema bump) and the text is what it is written from.
            raw = self._read_bytes(path)
            text = raw.decode("utf-8") if raw is not None else None
            if text is None:
                continue  # unreadable now; it keeps whatever the index last knew
            if remembered is None or remembered[0] != mtime:
                if notes.is_ai_excluded(notes.parse(text)[0]):
                    self._cache_flag(db, path, mtime, excluded=True)
                    continue
                self._cache_flag(db, path, mtime, excluded=False)
            seen.add(path)
            stamps[path] = mtime
            texts[path] = text
            digests[path] = raw
            changed.append(path)
        for path in set(cached) - walked:
            db.execute("DELETE FROM ai_flags WHERE path = ?", (path,))
        removed = set(known) - seen
        added = [path for path in changed if path not in known]
        for path in changed:
            if path in known:
                db.execute("DELETE FROM notes WHERE rowid = ?", (known[path][0],))
                db.execute("DELETE FROM edges WHERE source = ?", (path,))
            # Store the stamp just scanned, not the one the index held: writing the old value back
            # made every note look changed forever, so each search re-read and re-inserted the vault.
            self._insert_note(db, path, stamps[path], texts[path])
            self._put_meta(db, notes.describe(path, digests[path], texts[path], stamps[path]))
        for path in removed:
            db.execute("DELETE FROM notes WHERE rowid = ?", (known[path][0],))
            db.execute("DELETE FROM notes_meta WHERE path = ?", (path,))
            db.execute("DELETE FROM edges WHERE source = ? OR target = ?", (path, path))
        for path in changed:
            self._put_edges(db, path, links.Index(sorted(seen)), texts[path])
        if added or removed:
            # A note appearing or vanishing changes what existing `[[links]]` resolve to - and a
            # note the valve just excluded vanishes in exactly this sense, taking every edge that
            # pointed at it with it.
            self._put_edges_all(db, seen, texts)
        if changed or removed:
            self._put_degrees(db)
        db.commit()

    def _cache_flag(self, db: sqlite3.Connection, path: str, mtime: int, *, excluded: bool) -> None:
        db.execute(
            "INSERT OR REPLACE INTO ai_flags(path, mtime, excluded) VALUES (?, ?, ?)",
            (path, mtime, 1 if excluded else 0),
        )

    def _put_edges_all(self, db: sqlite3.Connection, seen: set[str], texts: dict[str, str]) -> None:
        """Rebuild `edges` from every visible note.

        Edges are rebuilt whenever any note or the set of notes changed, because a resolved
        `[[link]]` depends on which notes exist: a note the valve excludes takes its outgoing
        edges and every edge that pointed at it with it, and no reader of `edges` can then see a
        private path in either direction.
        """
        db.execute("DELETE FROM edges")
        link_index = links.Index(sorted(seen))
        for path in sorted(seen):
            text = texts.get(path)
            if text is None:
                text = self._read(path)
            if text is None:
                continue
            for target in sorted(links.outgoing(link_index, path, text)):
                if target != path:
                    db.execute("INSERT INTO edges(source, target) VALUES (?, ?)", (path, target))

    @staticmethod
    def _put_meta(db: sqlite3.Connection, meta: notes.NoteMeta) -> None:
        db.execute(
            "INSERT OR REPLACE INTO notes_meta(path, mtime, content_hash, folder, title, summary, "
            "status, order_pos, frontmatter_json, tags_json, out_degree, in_degree, parse_error) "
            "VALUES (:path, :mtime, :content_hash, :folder, :title, :summary, :status, :order_pos, "
            ":frontmatter_json, :tags_json, :out_degree, :in_degree, :parse_error)",
            meta,
        )

    @staticmethod
    def _put_degrees(db: sqlite3.Connection) -> None:
        """Refresh both link degrees from the settled `edges`, so they always agree with it."""
        db.execute(
            "UPDATE notes_meta SET "
            "out_degree = (SELECT COUNT(*) FROM edges WHERE edges.source = notes_meta.path), "
            "in_degree = (SELECT COUNT(*) FROM edges WHERE edges.target = notes_meta.path)"
        )

    def _read(self, path: str) -> str | None:
        try:
            return (self.vault / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def _read_bytes(self, path: str) -> bytes | None:
        """The note's raw file bytes, which are both its text and its content hash."""
        try:
            return (self.vault / path).read_bytes()
        except OSError:
            return None

    def _insert_note(self, db: sqlite3.Connection, path: str, mtime: int, text: str) -> None:
        frontmatter, _ = notes.parse(text)
        title = notes.title(path, text)
        note_tags = " ".join(notes.note_tags(text, frontmatter))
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

    def _walk(self):
        """Yield (vault-relative posix path, mtime_ns) for every `.md` file, in a stable order.

        Two things are missing from what a human sees in the vault, and both are deliberate:
        directories beginning with `.` and the root `ark/` are Ark's own state. The privacy valve
        is applied by `_sync` on top of this, so a note it excludes never reaches `notes`,
        `notes_meta` or `edges` at all — which is what makes `search`, `query_notes`, `recall` and
        every `related_links` pointer leak-free by construction, in both edge directions.
        """
        root = self.vault.resolve()

        def visit(directory: Path, prefix: str):
            at_root = directory == root
            try:
                entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
            except OSError:
                return
            for entry in entries:
                name = entry.name
                if entry.is_dir(follow_symlinks=False):
                    if name.startswith(".") or (at_root and name == "ark"):
                        continue
                    yield from visit(Path(entry.path), f"{prefix}{name}/")
                    continue
                if not name.endswith(".md"):
                    continue
                try:
                    mtime = entry.stat().st_mtime_ns
                except OSError:
                    continue  # vanished between listing and stat
                if entry.is_symlink() and not Path(entry.path).resolve().is_relative_to(root):
                    continue  # a link to a file outside the vault is not part of it
                yield f"{prefix}{name}", mtime

        yield from visit(root, "")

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
        # The demotion multiplies the *ordering* score only, and it sits behind the matched-term
        # count, so a note that matched fewer words can never overtake one that matched more.
        # Ties — including the ties the demotion itself creates — break by path.
        demoted = _draft_paths(db, [path for path, _ in everything])
        everything.sort(key=lambda item: (
            -item[1][3],
            -(item[1][4] * (DRAFT_FACTOR if item[0] in demoted else 1.0)),
            item[0],
        ))
        chosen = everything[:limit]
        raw_terms = [t.lower() for t in query.split()]
        summaries = _summaries(db, [path for path, _ in chosen])
        return [_hit(path, e[1], e[2], raw_terms, e[4], rank, summaries.get(path))
                for rank, (path, e) in enumerate(chosen, start=1)]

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


def _summaries(db, paths: list[str]) -> dict[str, str]:
    """The notes' L0 `summary`, keyed by path, leaving out the notes that do not declare one.

    `notes_meta` stores a missing summary as `""`; a hit reports that absence as `None`, so a
    caller can tell "no summary" from "an empty one" without reading the note.
    """
    if not paths:
        return {}
    holes = ", ".join("?" * len(paths))
    return {
        path: summary
        for path, summary in db.execute(
            f"SELECT path, summary FROM notes_meta WHERE path IN ({holes})", paths
        )
        if summary
    }


def _draft_paths(db, paths: list[str]) -> set[str]:
    """The notes among `paths` whose declared `status` marks them as unfinished.

    A note that declares no `status` is a finished note: the demotion is for a note its author
    explicitly called a draft or an archive, not for every note written before the property
    existed. `published` and `active` are final, and so is any other status the vault invents.
    """
    if not paths:
        return set()
    holes = ", ".join("?" * len(paths))
    return {
        path
        for path, status in db.execute(
            f"SELECT path, status FROM notes_meta WHERE path IN ({holes})", paths
        )
        if status in DRAFT_STATUSES
    }


def _norm_tag(tag: str) -> str:
    return tag.strip().lstrip("#").lower()


def _hit(path: str, title: str, body: str, terms: list[str], score: float, rank: int,
         summary: str | None = None) -> Hit:
    lines = body.splitlines()
    number, text = 1, lines[0] if lines else ""
    for i, line in enumerate(lines, start=1):
        if any(t in line.lower() for t in terms):
            number, text = i, line
            break
    at = min((p for p in (text.lower().find(t) for t in terms) if p >= 0), default=0)
    start = max(0, at - SNIPPET_RADIUS)
    snippet = text[start : at + SNIPPET_RADIUS].strip()
    return Hit(path=path, title=title, snippet=snippet, line=number,
               summary=summary, section=_section(path, lines, number), score=score, rank=rank,
               related_links=[])


def _section(path: str, lines: list[str], number: int) -> str:
    """`path > ## heading` for the nearest ATX heading containing line `number`; else `path`.

    The nearest heading is the last one at or above the matched line, so a match under `### 细节`
    names that section and not every heading above it: the caller needs the one place to read
    next. A line before the first heading, or a note with no headings, is the whole note. A
    fenced `#` line is quoted code and never a section — the fence walk is the same one
    `ark_core.editing._headings` uses for `outline` and `patch`.
    """
    found = editing._headings(lines)
    nearest = None
    for index, level, title in found:
        if index + 1 > number:
            break  # headings are in document order, so every later one is below the line
        nearest = (level, title)
    if nearest is None:
        return path
    level, title = nearest
    return f"{path} > {'#' * level} {title}"


def register(mcp: MCPServer, config: Config) -> None:
    index = Index(config.vault, config.ai_exclude)

    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def search(
        query: str, path: str | None = None, tags: list[str] | None = None, limit: int = 10
    ) -> list[Hit]:
        """Find notes by their own text and metadata. This is the vault; memory lives elsewhere.

        Chinese and Latin words both work, one or two characters included, and a title, tag or
        path hit outranks a body mention. Every word of `query` is required; when that returns
        fewer than `limit` notes, notes matching only some words fill in, best match first.
        `path` limits to a directory or note, `tags` to notes carrying all of them.
        Each hit has the note's path, title, a snippet and the 1-based line, plus `summary` (the
        note's own `summary` property, `null` when it has none), `section` (the heading the line
        fell under, as `path > ## heading`; just the path above the first heading) and
        `related_links`: up to a few one-hop outgoing and backlink pointers (path, title,
        direction) for the top hits, excluding notes already in the results.
        `score` is how well the note matched and `rank` is the order results are served in: only
        `rank` is affected by a note's `status`, where an explicit `draft` or `archived` gives
        way to a finished note of comparable relevance. Read those notes with `read` when needed.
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

    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def query_notes(
        folder: str | None = None,
        tags_all: list[str] | None = None,
        tags_any: list[str] | None = None,
        where_props: dict[str, Any] | None = None,
        status: str | None = None,
        orphan: bool | None = None,
        sort_by: str = "path",
        descending: bool = False,
        limit: int = notes.DEFAULT_LIMIT,
    ) -> list[notes.NoteRecord]:
        """List notes by their metadata, without reading their text. Use it to take stock.

        Filters combine with AND: `folder` (a directory, subdirectories included), `tags_all`
        (every tag), `tags_any` (at least one), `where_props` (frontmatter equality, or
        membership when the property is a list), `status` (a note's `status`, normalised), and
        `orphan` (`true`: no links either way, `false`: only notes that have some).
        `sort_by` is one of path, mtime, title, order_pos, in_degree; `descending` reverses it,
        and ties break by path so the answer is reproducible. Each row carries the note's path,
        title, folder, summary, status, tags, order_pos, out_degree, in_degree, content_hash and
        `parse_error` (why its frontmatter could not be read, "" when it is fine).
        """
        if sort_by not in notes.SORT_COLUMNS:
            raise ToolError(f"sort_by must be one of {', '.join(notes.SORT_COLUMNS)}, got {sort_by!r}")
        if limit < 1:
            raise ToolError(f"limit must be at least 1, got {limit}")
        under = ""
        if folder:
            try:
                target = resolve_in_vault(config.vault, folder)
            except PathGuardError as e:
                raise ToolError(str(e)) from e
            under = target.relative_to(config.vault.resolve()).as_posix().removesuffix(".")
            if under == ".":
                under = ""
        index.sync()
        return index.notes_meta(
            folder=under,
            tags_all=tags_all,
            tags_any=tags_any,
            where_props=where_props,
            status=status,
            orphan=orphan,
            sort_by=sort_by,
            descending=descending,
            limit=min(limit, notes.MAX_LIMIT),
        )
