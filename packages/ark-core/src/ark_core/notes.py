"""The per-note metadata the derived index keeps: `notes_meta`, derived from the Markdown.

A note's identity, properties, tags and health all come from the file itself, so the first half
of this module is pure functions from a note's bytes to its row; `ark_core.index` owns the table
and writes the rows during sync. The second half answers `query_notes` from those rows — one SQL
statement per call, with every filter pushed into SQLite so the cost does not grow with the vault.

A broken frontmatter block is a *diagnosis*, not a failure: the note still gets a row, its
`parse_error` says what a human should fix, and the rest of the vault syncs as usual.
"""

import hashlib
import json
import re
import sqlite3
from typing import Any, TypedDict

import yaml

#: Frontmatter key that marks a note as invisible to AI retrieval (`ark_ai: false`).
AI_KEY = "ark_ai"
#: Frontmatter key naming the optional sort position `query_notes` orders by.
ORDER_KEY = "order_pos"
CLOSE = re.compile(r"^---[ \t]*\r?$", re.MULTILINE)
INLINE_TAG = re.compile(r"(?:^|\s)#([\w/-]+)")

#: The columns `query_notes` will sort by, mapped to the `notes_meta` column they order.
SORT_COLUMNS = {
    "path": "path",
    "mtime": "mtime",
    "title": "title",
    "order_pos": "order_pos",
    "in_degree": "in_degree",
}
DEFAULT_LIMIT = 50
MAX_LIMIT = 500


class NoteMeta(TypedDict):
    path: str
    mtime: int
    content_hash: str
    folder: str
    title: str
    summary: str
    status: str
    order_pos: float | None
    frontmatter_json: str
    tags_json: str
    out_degree: int
    in_degree: int
    parse_error: str


def split_frontmatter(text: str) -> tuple[str | None, str]:
    """The frontmatter block (without its `---` fences) and the body; `None` when there is none.

    Follows what Obsidian and the write tools treat as frontmatter: the file must start with a
    `---` line, and the block ends at the next `---` line. Both CRLF and LF notes are read the
    same way, because a note saved on Windows is not a different kind of note.
    """
    if not text.startswith("---"):
        return None, text
    if text[3:4] not in ("\n", "\r", ""):
        return None, text
    match = CLOSE.search(text, 3)
    if match is None:
        return None, text
    body = text[match.end() :].lstrip("\r\n")
    return text[3 : match.start()], body


def parse(text: str) -> tuple[dict[str, Any], str]:
    """Top-level frontmatter properties and a readable diagnosis ("" when it parsed).

    The value is whatever YAML says it is, so `false` is the boolean and `"false"` the string;
    callers decide what a key means. A block that is not a mapping is not frontmatter.
    """
    block, _ = split_frontmatter(text)
    if block is None:
        return {}, ""
    try:
        loaded = yaml.safe_load(block)
    except yaml.YAMLError as e:
        return {}, readable_yaml_error(e)
    if loaded is None:
        return {}, ""
    if not isinstance(loaded, dict):
        return {}, f"frontmatter is not a mapping of keys to values: {type(loaded).__name__}"
    return loaded, ""


def readable_yaml_error(error: yaml.YAMLError) -> str:
    """One line naming where the block broke and what the parser objected to."""
    where, why = "", ""
    mark = getattr(error, "problem_mark", None)
    if mark is not None:
        where = f" at line {mark.line + 1}, column {mark.column + 1}"
    problem = getattr(error, "problem", None)
    if problem:
        why = f": {problem}"
    elif str(error).strip():
        why = f": {str(error).strip().splitlines()[0]}"
    return f"frontmatter is not valid YAML{where}{why}"


def is_ai_excluded(frontmatter: dict[str, Any]) -> bool:
    """Whether `ark_ai: false` marks this note as AI-invisible.

    The key is matched case-insensitively, because YAML does not decide a key's spelling and a
    human writes `ARK_AI` as readily as `ark_ai`. Written `false` the value is the boolean; a
    hand-written file may quote it (`"false"`, `"no"`, `"off"`, `"0"`), so those string forms are
    read the same way. Any other value, or no key, leaves the note visible.
    """
    for key, value in frontmatter.items():
        if str(key).strip().casefold() != AI_KEY:
            continue
        if isinstance(value, bool):
            return not value
        return isinstance(value, str) and value.strip().casefold() in ("false", "no", "off", "0")
    return False


def normalize_tags(tags: Any) -> list[str]:
    """The note's tags as a sorted, de-duplicated, lowercased list without the `#`."""
    return sorted({found for tag in _raw_tags(tags) if (found := _norm_tag(tag))})


def _raw_tags(value: Any) -> list[str]:
    if isinstance(value, str):
        return [part for part in re.split(r"[,\s]+", value.strip().strip("[]")) if part]
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    return []


def _norm_tag(tag: str) -> str:
    return str(tag).strip().lstrip("#").lower()


def note_tags(text: str, frontmatter: dict[str, Any]) -> list[str]:
    """Every tag a note carries: the frontmatter `tags:` property plus inline `#tags` in the body."""
    _, body = split_frontmatter(text)
    inline = [tag for tag in INLINE_TAG.findall(body) if not tag.isdigit()]
    return normalize_tags(_raw_tags(frontmatter.get("tags")) + inline)


def content_hash(raw: bytes) -> str:
    """SHA-256 of the file's raw bytes, the same identity the write tools book a version under."""
    return hashlib.sha256(raw).hexdigest()


def title(path: str, text: str) -> str:
    """The note's name: its first `# ` heading, else the file stem."""
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return path.rsplit("/", 1)[-1].removesuffix(".md")


def folder(path: str) -> str:
    """The note's parent directory as a posix path; `""` at the vault root."""
    return path.rpartition("/")[0]


def summary_of(frontmatter: dict[str, Any]) -> str:
    """The L0 `summary` property when it is text; otherwise `""` rather than an invented one."""
    value = frontmatter.get("summary")
    return value.strip() if isinstance(value, str) else ""


def status_of(frontmatter: dict[str, Any]) -> str:
    """The normalized `status` property; `""` when the note does not declare one."""
    value = frontmatter.get("status")
    return value.strip().lower() if isinstance(value, str) else ""


def order_of(frontmatter: dict[str, Any]) -> float | None:
    """The optional `order_pos` sort position, when it is a number (`bool` is not)."""
    value = frontmatter.get(ORDER_KEY)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def describe(path: str, raw: bytes, text: str, mtime: int) -> NoteMeta:
    """The `notes_meta` row for one note, from its bytes and its already-decoded text."""
    frontmatter, parse_error = parse(text)
    return NoteMeta(
        path=path,
        mtime=mtime,
        content_hash=content_hash(raw),
        folder=folder(path),
        title=title(path, text),
        summary=summary_of(frontmatter),
        status=status_of(frontmatter),
        order_pos=order_of(frontmatter),
        frontmatter_json=json.dumps(frontmatter, ensure_ascii=False, sort_keys=True, default=str),
        tags_json=json.dumps(note_tags(text, frontmatter), ensure_ascii=False),
        out_degree=0,
        in_degree=0,
        parse_error=parse_error,
    )


# --- answering `query_notes` from the rows -------------------------------------------------
class NoteRecord(TypedDict):
    path: str
    title: str
    folder: str
    summary: str
    status: str
    tags: list[str]
    order_pos: float | None
    out_degree: int
    in_degree: int
    content_hash: str
    parse_error: str


def _folder_clause(folder: str) -> tuple[list[str], list[Any]]:
    """`folder` and everything under it; a sibling directory sharing the prefix does not match."""
    if not folder:
        return [], []
    return ["(folder = ? OR instr(folder, ?) = 1)"], [folder, folder + "/"]


def _tag_name(tag: str) -> str:
    return tag.strip().lstrip("#").lower()


def _tag_clauses(tags_all: list[str], tags_any: list[str]) -> tuple[list[str], list[Any]]:
    """Each `tags_all` tag must be present, and at least one `tags_any` tag must be.

    Tags are compared through SQLite's `json_each` over the stored JSON array, lowercased on both
    sides, so the normalization is identical for every filter.
    """
    where: list[str] = []
    params: list[Any] = []
    member = (
        "EXISTS (SELECT 1 FROM json_each(notes_meta.tags_json) AS tag "
        "WHERE LOWER(CAST(tag.value AS TEXT)) = ?)"
    )
    for tag in tags_all:
        where.append(member)
        params.append(_tag_name(tag))
    wanted = [_tag_name(tag) for tag in tags_any]
    if wanted:
        holes = ", ".join("?" * len(wanted))
        where.append(
            "EXISTS (SELECT 1 FROM json_each(notes_meta.tags_json) AS tag "
            f"WHERE LOWER(CAST(tag.value AS TEXT)) IN ({holes}))"
        )
        params.extend(wanted)
    return where, params


def _compare_text(value: Any) -> str:
    """The string a property value is compared as: booleans by their YAML spelling, text verbatim."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip().lower()


def _prop_clauses(where_props: dict[str, Any]) -> tuple[list[str], list[Any]]:
    """Frontmatter property matches: scalar equality, or membership when the property is a list."""
    where: list[str] = []
    params: list[Any] = []
    for key, value in where_props.items():
        where.append(
            "EXISTS (SELECT 1 FROM json_each(notes_meta.frontmatter_json) AS prop "
            "WHERE prop.key = ? AND ("
            "LOWER(CAST(prop.value AS TEXT)) = ? "
            "OR (prop.type = 'array' AND EXISTS ("
            "SELECT 1 FROM json_each(prop.value) AS item WHERE LOWER(CAST(item.value AS TEXT)) = ?))))"
        )
        wanted = _compare_text(value)
        params.extend([key, wanted, wanted])
    return where, params


def build(  # noqa: PLR0913 - one keyword per documented filter
    folder: str = "",
    tags_all: list[str] | None = None,
    tags_any: list[str] | None = None,
    where_props: dict[str, Any] | None = None,
    status: str | None = None,
    orphan: bool | None = None,
    sort_by: str = "path",
    descending: bool = False,
    limit: int = DEFAULT_LIMIT,
) -> tuple[str, list[Any]]:
    """The SQL that answers one `query_notes` call, and the parameters it binds.

    Ties always break by `path`, so the same filters give the same order every time. A note
    without an `order_pos` sorts last whichever direction is asked for: an unset sort position
    is not position zero.
    """
    where: list[str] = []
    params: list[Any] = []
    for clauses, values in (
        _folder_clause(folder),
        _tag_clauses(tags_all or [], tags_any or []),
        _prop_clauses(where_props or {}),
    ):
        where.extend(clauses)
        params.extend(values)
    if status is not None:
        where.append("status = ?")
        params.append(status.strip().lower())
    if orphan is True:
        where.append("out_degree = 0 AND in_degree = 0")
    elif orphan is False:
        where.append("(out_degree > 0 OR in_degree > 0)")
    column = SORT_COLUMNS[sort_by]
    order = "DESC" if descending else "ASC"
    tie_break = f"{column} IS NULL, {column} {order}, path ASC" if column != "path" else f"path {order}"
    sql = (
        "SELECT path, title, folder, summary, status, tags_json, order_pos, out_degree, in_degree, "
        "content_hash, parse_error FROM notes_meta "
        f"{'WHERE ' + ' AND '.join(where) + ' ' if where else ''}ORDER BY {tie_break} LIMIT ?"
    )
    return sql, [*params, limit]


def run(db: sqlite3.Connection, **filters: Any) -> list[NoteRecord]:
    """The matching notes, each reduced to the metadata a caller reasons about."""
    sql, params = build(**filters)
    return [
        NoteRecord(
            path=path,
            title=title,
            folder=folder,
            summary=summary,
            status=status,
            tags=json.loads(tags_json),
            order_pos=order_pos,
            out_degree=out_degree,
            in_degree=in_degree,
            content_hash=content_hash,
            parse_error=parse_error,
        )
        for path, title, folder, summary, status, tags_json, order_pos, out_degree, in_degree,
        content_hash, parse_error in db.execute(sql, params)
    ]