"""Collect entries: one pending record per normalized web-article link; the file is the authority.

Issue 01 contract: create + list + dedup + refusal. Extraction, summaries and lifecycle
states arrive with later issues; the note format leaves room for them (frontmatter keys
are additive, the body stays free).
"""

import hashlib
import re
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, unquote, urlsplit, urlunsplit

import yaml

STATUSES = ("pending", "processing", "success", "failed")
SOURCES = ("article", "bili")

# Parameters ad networks append for their own bookkeeping: dropping them cannot change
# which article a link identifies, while anything else (a paginator page, a language
# code...) stays and keeps two articles distinct. The set grows only by well-known
# tracking names, never by guessing.
TRACKING_PARAMS = frozenset({"_ga", "fbclid", "gclid", "igshid", "mc_cid", "mc_eid", "msclkid"})
TRACKING_PREFIXES = ("utm_",)

# Extensions a CMS puts on the file it serves; never part of a title.
PAGE_EXTENSIONS = re.compile(r"\.(html?|xhtml|php|aspx?|jsp)$", re.IGNORECASE)

# Issue 01 accepts web articles only; the bili source arrives with the extension seam
# (issue 02). The refusal is a product answer, so it says what will and will not work.
BILI_MESSAGE = "bilibili links are not supported yet: Collect currently accepts web article links only"


def _is_bilibili(host):
    return host == "bilibili.com" or host.endswith(".bilibili.com") \
        or host == "b23.tv" or host.endswith(".b23.tv")


def parse_offset_at(value, field):
    """A nullable offset-aware timestamp, refused rather than guessed; `field` names it in errors."""
    if value is None:
        return None
    if isinstance(value, datetime):
        value = value.isoformat()
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an offset ISO timestamp or null")
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} must be an offset ISO timestamp or null") from None
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError(f"{field} must include a UTC offset")
    return stamp


def _split(text):
    """Raw frontmatter properties and body of a note; both sides of one contract."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise ValueError("collect entry requires frontmatter")
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        raise ValueError("unclosed collect entry frontmatter")
    props = yaml.safe_load("".join(lines[1:end]))
    if not isinstance(props, dict):
        raise ValueError("collect entry frontmatter must be a mapping")
    return props, "".join(lines[end + 1:])


def _is_tracking(key):
    folded = key.casefold()
    return folded in TRACKING_PARAMS or folded.startswith(TRACKING_PREFIXES)


def normalize_url(value):
    """Validate one web-article link and return its stable identity string.

    Per the spec only tracking parameters and the in-page anchor are ignored: the
    identity canonicalizes scheme and host case and the empty path, drops the fragment
    and the tracking parameters, and keeps every other query parameter (order
    insensitively). A parameter that can identify a different article - a paginator
    page, an edition - must stay. Refused rather than guessed: anything without an
    http(s) scheme and a host is an error.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError("url must be a nonempty http(s) web link")
    parts = urlsplit(value.strip())
    host = (parts.hostname or "").strip().lower()
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc or not host:
        raise ValueError("url must be a nonempty http(s) web link")
    pairs = sorted((key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                   if not _is_tracking(key))
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/",
                       urlencode(pairs), "")), host, parts


def derived_title(parts, host):
    """A display title read off the link itself, never fetched: the decoded last path
    segment without a known page extension, falling back to the host. Honest placeholder
    metadata until extraction fills in the real title."""
    segments = [segment for segment in parts.path.split("/") if segment]
    if segments:
        leaf = PAGE_EXTENSIONS.sub("", unquote(segments[-1]))
        text = re.sub(r"[-_\s]+", " ", leaf).strip()
        if text:
            return text
    return host


def entry_note(record):
    """The whole note of one collect entry: frontmatter only, no body yet."""
    props = {key: record[key] for key in ("id", "url", "title", "source", "status", "created_at")}
    return f"---\n{yaml.safe_dump(props, sort_keys=False, allow_unicode=True)}---\n"


def parse_entry(text, path):
    """One collect entry parsed from its note; invalid core fields still raise.

    The identity is recomputed from the stored link on every read, so the current
    normalization rule - not a key frozen at creation time - decides what counts as
    the same source."""
    props, _ = _split(text)
    for field in ("id", "url", "title"):
        if not isinstance(props.get(field), str) or not props[field].strip():
            raise ValueError(f"{field} must be nonempty text")
    if props.get("source") not in SOURCES:
        raise ValueError(f"source must be one of {', '.join(SOURCES)}")
    if props.get("status") not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}")
    created = parse_offset_at(props.get("created_at"), "created_at")
    if created is None:
        raise ValueError("created_at must be an offset ISO timestamp")
    identity, _, _ = normalize_url(props["url"])
    return {"id": props["id"], "url": props["url"], "title": props["title"],
            "source": props["source"], "status": props["status"],
            "created_at": created.isoformat(), "path": path,
            "_identity": identity, "_created": created}


def _public(entry):
    """The HTTP answer for one entry: the record fields, none of the internal keys."""
    return {key: value for key, value in entry.items() if not key.startswith("_")}


async def list_entries(vault):
    """Every parsable entry note plus the problems of the rest; the files are the authority.

    Newest first (the collection's natural reading order), ties by stable ID. Two notes
    claiming one normalized source hide each other and land in problems, like duplicate
    task IDs: the conflict is the problem, not one of the two notes."""
    records, problems, duplicate = {}, [], set()
    for path in vault.paths():
        try:
            entry = parse_entry(await vault.read(vault.relative(path)), path)
        except (ValueError, yaml.YAMLError, OSError) as e:
            problems.append({"path": path, "error": str(e)})
            continue
        if entry["_identity"] in records:
            duplicate.add(entry["_identity"])
            problems.append({"path": path, "error": f"duplicate collection source: {entry['_identity']}"})
            continue
        records[entry["_identity"]] = entry
    for identity in duplicate:
        first = records.pop(identity)
        problems.append({"path": first["path"], "error": f"duplicate collection source: {identity}"})
    entries = sorted(records.values(), key=lambda entry: entry["id"])
    entries.sort(key=lambda entry: entry["_created"], reverse=True)  # stable: ties stay ID-ascending
    return {"entries": entries, "problems": sorted(problems, key=lambda problem: problem["path"])}


async def _find(vault, identity):
    for entry in (await list_entries(vault))["entries"]:
        if entry["_identity"] == identity:
            return entry
    return None


async def create_entry(vault, url, title=None):
    """Create one pending entry for `url`, or return the entry the normalized source
    already has (`created=False`).

    The identity string names the note file, so the Core write's `mode="create"`
    existence check - evaluated under the service's own write lock - is the atomic
    dedup: two concurrent submissions of one source produce exactly one note, and the
    loser's refused write falls back to reading the winner. No summary note, no second
    capture: creating an entry is the whole side effect."""
    identity, host, parts = normalize_url(url)
    if _is_bilibili(host):
        raise ValueError(BILI_MESSAGE)
    display = title
    if display is None:
        display = derived_title(parts, host)
    if not isinstance(display, str) or not display.strip():
        raise ValueError("title must be nonempty text or null")
    entry_id = "c-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    existing = await _find(vault, identity)
    if existing is not None:
        return existing, False
    record = {"id": entry_id, "url": url.strip(), "title": display.strip(),
              "source": "article", "status": "pending",
              "created_at": datetime.now().astimezone().isoformat()}
    try:
        path = await vault.write(f"{entry_id}.md", entry_note(record))
    except ValueError as e:
        # A concurrent submission of the same source reached the Core write first: the
        # refusal reads either "note already exists" (the check ran after the winner's
        # apply) or "file is being modified by active operation ..." (the winner's
        # operation is still open). Either way the record is on disk - find it and
        # answer with it; any other failure still surfaces.
        existing = await _find(vault, identity)
        if existing is None:
            raise ValueError(f"could not create the collect entry, the write was refused: {e}") from e
        return existing, False
    return {**record, "path": path}, True


async def setup(ctx):
    async def http_list(request):
        result = await list_entries(ctx.vault)
        return {"entries": [_public(entry) for entry in result["entries"]],
                "problems": result["problems"]}

    ctx.http("/entries", http_list)

    async def http_create(request):
        try:
            data = await request.json()
        except ValueError:
            raise ValueError("request body must be JSON") from None
        if not isinstance(data, dict):
            raise ValueError("request body must be a JSON object")
        record, created = await create_entry(ctx.vault, data.get("url"), data.get("title"))
        return {"entry": _public(record), "created": created}

    ctx.http("/entries", http_create, method="POST")
