"""Long-term memory: entries in `ark/memory/<id>.md`, the confirmation log `ark/feedback.jsonl`, and the tools.

A memory id is an identifier, not a path: tools take only ids that match `ID_RE`, so nothing a caller
sends can name a file outside `ark/memory/`. Every write goes through `commit_paths`, so each call is
one git commit that `undo` can revert, with the entry change and its log line together.
"""

import json
import re
import secrets
import sqlite3
import string
import threading
from datetime import datetime
from pathlib import Path
from typing import TypedDict

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core import contract
from ark_core import index as index_db
from ark_core.config import Config
from ark_core.editing import _yaml_value
from ark_core.history import WRITE_LOCK, commit_paths, one_line

ID_RE = re.compile(r"m-\d{8}-[a-z0-9]{4}")
ID_SUFFIX = string.ascii_lowercase + string.digits
STATUSES = ("inferred", "confirmed")
FIELD_ORDER = ("id", "kind", "status", "quote", "source", "host", "created", "updated", "supersedes", "confirmed_via")
FEEDBACK_REL = "ark/feedback.jsonl"

FORGET_NOTE = (
    "the current file is deleted and the entry is no longer used. Copies in git history and in "
    f"{FEEDBACK_REL} are not erased."
)


class MemoryHit(TypedDict):
    id: str
    kind: str
    status: str
    updated: str
    content: str
    confirmed_via: str | None


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _mtime_iso(path: Path) -> str:
    """The file's modification time, for an entry whose frontmatter has no `updated`."""
    return datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="milliseconds")


def _check_id(memory_id: str) -> str:
    if not ID_RE.fullmatch(memory_id):
        raise ToolError(f"not a memory id (expected m-YYYYMMDD-xxxx): {memory_id!r}")
    return memory_id


def _entry_rel(memory_id: str) -> str:
    return f"ark/memory/{memory_id}.md"


def new_id(vault: Path) -> str:
    """A fresh memory id; Core generates them, callers never choose one."""
    while True:
        memory_id = f"m-{datetime.now():%Y%m%d}-{''.join(secrets.choice(ID_SUFFIX) for _ in range(4))}"
        if not (vault / _entry_rel(memory_id)).exists():
            return memory_id


def save_entry(vault: Path, memory_id: str, fields: dict[str, str], text: str) -> None:
    path = vault / _entry_rel(memory_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_render(fields, text), encoding="utf-8", newline="\n")


def entry_texts(vault: Path) -> list[str]:
    """The text of every readable current entry, newest update first."""
    found = []
    for path in (vault / "ark" / "memory").glob("*.md") if (vault / "ark" / "memory").is_dir() else []:
        if not ID_RE.fullmatch(path.stem):
            continue
        try:
            fields, text = _parse(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        found.append((fields.get("updated") or _mtime_iso(path), text))
    return [text for _, text in sorted(found, reverse=True)]


def _render(fields: dict[str, str], text: str) -> str:
    lines = [f"{key}: {_yaml_value(fields[key])}\n" for key in FIELD_ORDER if key in fields]
    return "---\n" + "".join(lines) + "---\n" + text.strip() + "\n"


def _parse(content: str) -> tuple[dict[str, str], str]:
    """(frontmatter fields, body) of an entry file; raises ValueError for anything else.

    Only `id` and `status` are required: entries are ordinary notes the user may edit by hand, and
    the design calls `kind` a suggestion. A missing `kind` or `updated` used to make the entry
    disappear from search and from the memory panel entirely.
    """
    end = content.find("\n---\n", 3) if content.startswith("---\n") else -1
    if end == -1:
        raise ValueError("no frontmatter")
    fields = {}
    for line in content[4 : end + 1].splitlines():
        key, sep, value = line.partition(": ")
        if not sep:
            raise ValueError(f"bad frontmatter line: {line!r}")
        fields[key] = json.loads(value) if value.startswith('"') else value
    if not {"id", "status"} <= fields.keys():
        raise ValueError("missing frontmatter fields")
    fields.setdefault("kind", "")
    return fields, content[end + 5 :].strip()


class MemoryIndex:
    """The `memories` FTS table in `.ark/index.db`, apart from the notes table.

    Like the notes index it is derived: each search syncs it from the entry files first.
    """

    def __init__(self, vault: Path):
        self.vault = vault
        self.directory = vault / "ark" / "memory"
        self._lock = threading.Lock()

    def search(self, query: str, status: str | None, kind: str | None, limit: int) -> list[MemoryHit]:
        with self._lock:
            db = index_db.connect(self.vault, timeout=30)
            try:
                self._sync(db)
                rows = self._query(db, query, status, kind)
            finally:
                db.close()
        if not query.strip():
            rows.sort(key=lambda r: (datetime.fromisoformat(r[3]), r[0]), reverse=True)
        # Parse confirmed_via from content for each hit
        hits = []
        for i, k, s, u, c in rows[:limit]:
            confirmed_via = None
            try:
                fields, _ = _parse(c)
                confirmed_via = fields.get("confirmed_via")
            except (ValueError, KeyError):
                pass
            hits.append(MemoryHit(id=i, kind=k, status=s, updated=u, content=c, confirmed_via=confirmed_via))
        return hits

    def _sync(self, db: sqlite3.Connection) -> None:
        known = {i: (rowid, content) for rowid, i, content in db.execute("SELECT rowid, id, content FROM memories")}
        seen = set()
        for path in sorted(self.directory.glob("*.md")) if self.directory.is_dir() else []:
            if not ID_RE.fullmatch(path.stem):
                continue
            try:
                content = path.read_text(encoding="utf-8")
                fields, text = _parse(content)
            except (OSError, UnicodeDecodeError, ValueError):
                continue
            seen.add(path.stem)
            if path.stem in known and known[path.stem][1] == content:
                continue
            if path.stem in known:
                db.execute("DELETE FROM memories WHERE rowid = ?", (known[path.stem][0],))
            body = f"{text}\n{fields.get('quote', '')}"
            # Ordering needs a timestamp; a hand-written entry without `updated` falls back to the
            # file's own mtime instead of breaking the panel's newest-first list.
            updated = fields.get("updated") or _mtime_iso(path)
            db.execute(
                "INSERT INTO memories(id, kind, status, updated, content, f_body) VALUES (?, ?, ?, ?, ?, ?)",
                (path.stem, fields["kind"], fields["status"], updated, content, " ".join(index_db.tokens(body))),
            )
        for memory_id, (rowid, _) in known.items():
            if memory_id not in seen:
                db.execute("DELETE FROM memories WHERE rowid = ?", (rowid,))
        db.commit()

    def _query(self, db: sqlite3.Connection, query: str, status: str | None, kind: str | None) -> list[tuple]:
        """Rows ordered by how many query words they matched, then by BM25 over the entry text.

        The same two-stage ordering the notes index uses: an entry mentioning every word beats
        one mentioning some, so a query word nobody wrote does not hide the entry that answers.
        """
        terms = index_db.query_terms(query)
        filters, fparams = [], []
        for column, value in (("status", status), ("kind", kind)):
            if value is not None:
                filters.append(f"{column} = ?")
                fparams.append(value)
        if not terms:
            clause = f"WHERE {' AND '.join(filters)}" if filters else ""
            return db.execute(f"SELECT id, kind, status, updated, content FROM memories {clause}", fparams).fetchall()
        scope = " AND ".join(["memories", *filters]) if filters else "memories"
        score = "bm25(memories, 0, 0, 0, 0, 0, ?)"
        matched: dict[str, list] = {}  # id -> [id, kind, status, updated, content, words hit, score]
        for term in terms:
            rows = db.execute(
                f"SELECT id, kind, status, updated, content, -{score} FROM memories "
                f"WHERE memories MATCH ? AND {scope}",
                (1.0, index_db._phrase(term), *fparams),
            )
            for row in rows:
                entry = matched.setdefault(row[0], [*row[:5], 0, 0.0])
                entry[5] += 1
                entry[6] += row[5]
        ordered = sorted(matched.values(), key=lambda e: (-e[5], -e[6], e[0]))
        return [tuple(entry[:5]) for entry in ordered]


def register(mcp: MCPServer, config: Config) -> None:
    vault = config.vault
    index = MemoryIndex(vault)

    def load(memory_id: str) -> tuple[dict[str, str], str]:
        try:
            return _parse((vault / _entry_rel(_check_id(memory_id))).read_text(encoding="utf-8"))
        except FileNotFoundError as e:
            raise ToolError(f"memory not found: {memory_id}") from e
        except (UnicodeDecodeError, ValueError) as e:
            raise ToolError(f"memory entry is unreadable: {memory_id}: {e}") from e

    def log(memory_id: str, action: str, via: str, before: object, after: object) -> None:
        row = {"ts": _now(), "id": memory_id, "action": action, "via": via, "before": before, "after": after}
        path = vault / FEEDBACK_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    @mcp.tool(meta=contract.contract(contract.VAULT_WRITE, contract.CORE))
    def remember(
        text: str,
        kind: str,
        quote: str | None = None,
        source: str | None = None,
        supersedes: str | None = None,
        host: str = "unknown",
    ) -> str:
        """Write a new long-term memory. It is always `inferred`; only `confirm` makes it `confirmed`.

        `supersedes` names an existing entry this one would replace: the new entry is a
        candidate, the named entry stays as it is until the candidate is confirmed.
        """
        if not text.strip():
            raise ToolError("text is empty")
        if not kind.strip():
            raise ToolError("kind is empty")
        host = one_line(host, "host")
        if supersedes is not None and not (vault / _entry_rel(_check_id(supersedes))).is_file():
            raise ToolError(f"supersedes names a memory that does not exist: {supersedes}")
        with WRITE_LOCK:  # the id is only free until another call writes it
            memory_id = new_id(vault)
            now = _now()
            fields = {"id": memory_id, "kind": kind.strip(), "status": "inferred"}
            for key, value in (("quote", quote), ("source", source)):
                if value:
                    fields[key] = value
            fields |= {"host": host, "created": now, "updated": now}
            if supersedes:
                fields["supersedes"] = supersedes
            rel = _entry_rel(memory_id)
            commit_paths(config, host, "remember", memory_id, [rel], lambda: save_entry(vault, memory_id, fields, text))
        if supersedes:
            return f"remembered {memory_id} (inferred): a candidate to replace {supersedes}, which stays in force until this one is confirmed"
        return f"remembered {memory_id} (inferred)"

    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def search_memory(
        query: str | None = None, status: str | None = None, kind: str | None = None, via: str | None = None, limit: int = 20
    ) -> list[MemoryHit]:
        """Search current memory entries; words are ANDed. Each hit has the entry's full text and its status.

        Without `query` the entries are listed by update time, newest first. `via` filters by `confirmed_via` field.
        """
        if status is not None and status not in STATUSES:
            raise ToolError(f"status must be one of {', '.join(STATUSES)}, got {status!r}")
        if limit < 1:
            raise ToolError(f"limit must be at least 1, got {limit}")
        hits = index.search(query or "", status, kind, limit)

        # Filter by via if specified
        if via is not None:
            filtered = []
            for hit in hits:
                try:
                    fields, _ = _parse(hit["content"])
                    if fields.get("confirmed_via") == via:
                        filtered.append(hit)
                except (ValueError, KeyError):
                    continue
            return filtered

        return hits

    def state(fields: dict[str, str], text: str) -> dict[str, str | None]:
        return {"status": fields["status"], "text": text, "quote": fields.get("quote")}

    @mcp.tool(meta=contract.contract(contract.VAULT_WRITE, contract.CORE))
    def confirm(id: str, quote: str | None = None, host: str = "unknown") -> str:
        """Mark an `inferred` memory as `confirmed`, and log it with `via` set to `host`.

        If the entry is a replacement candidate, the entry it supersedes is deleted in the same commit.
        """
        host = one_line(host, "host")
        with WRITE_LOCK:  # load and write under one lock, so the write is based on the current file
            fields, text = load(id)
            if fields["status"] == "confirmed":
                raise ToolError(f"memory {id} is already confirmed")
            rels = [_entry_rel(id), FEEDBACK_REL]
            old = fields.get("supersedes")
            replaced = old is not None and ID_RE.fullmatch(old) and (vault / _entry_rel(old)).is_file()
            if replaced:
                rels.append(_entry_rel(old))
            updated = fields | {"status": "confirmed", "updated": _now()}
            if host != "unknown":  # a caller that names no host leaves the channel unrecorded
                updated["confirmed_via"] = host
            if quote:
                updated["quote"] = quote

            def apply() -> None:
                save_entry(vault, id, updated, text)
                log(id, "confirm", host, state(fields, text), state(updated, text))
                if replaced:
                    (vault / _entry_rel(old)).unlink()

            commit_paths(config, host, "confirm", id, rels, apply)
        return f"confirmed {id}" + (f"; deleted the entry it replaced, {old}" if replaced else "")

    @mcp.tool(meta=contract.contract(contract.VAULT_WRITE, contract.CORE))
    def edit(id: str, text: str | None = None, status: str | None = None, host: str = "unknown") -> str:
        """Change a memory's text in place, or downgrade it with `status="inferred"`.

        The only status accepted is `inferred`; `confirm` is the one way to confirmed.
        """
        host = one_line(host, "host")
        if status is not None and status != "inferred":
            raise ToolError("status can only be set to 'inferred' (a downgrade); use confirm to confirm")
        if text is None and status is None:
            raise ToolError("nothing to change: give text or status")
        if text is not None and not text.strip():
            raise ToolError("text is empty")
        with WRITE_LOCK:  # load and write under one lock, so the write is based on the current file
            fields, old_text = load(id)
            new_text = old_text if text is None else text.strip()
            downgrade = status is not None and fields["status"] != "inferred"
            if new_text == old_text and not downgrade:
                raise ToolError(f"nothing to change in {id}")
            updated = fields | {"updated": _now()}
            if downgrade:
                updated["status"] = "inferred"
                updated.pop("confirmed_via", None)
            action = "downgrade" if downgrade else "edit"

            def apply() -> None:
                save_entry(vault, id, updated, new_text)
                log(id, action, host, state(fields, old_text), state(updated, new_text))

            commit_paths(config, host, "edit", id, [_entry_rel(id), FEEDBACK_REL], apply)
        return f"edited {id}" + (" (downgraded to inferred)" if downgrade else "")

    @mcp.tool(meta=contract.contract(contract.VAULT_WRITE, contract.CORE))
    def forget(id: str, host: str = "unknown") -> str:
        """Delete a memory so it is no longer used; the reply states what is not erased."""
        host = one_line(host, "host")
        with WRITE_LOCK:
            fields, text = load(id)

            def apply() -> None:
                (vault / _entry_rel(id)).unlink()
                log(id, "reject", host, state(fields, text), None)

            commit_paths(config, host, "forget", id, [_entry_rel(id), FEEDBACK_REL], apply)
        return f"forgot {id}: {FORGET_NOTE}"
