"""Collect entries and their linked summary notes; the files are the authority.

Issue 01 contract: one record per normalized web-article link, create + list + dedup +
refusal, `{"error"}` 400 conventions. Issue 02 turns the POST into the whole pipeline:
the fresh submission is processed synchronously inside the request - `article_fetch` via
the ark-article extension and the Core write boundary through `ctx.call_tool`, one
budget-managed model call for the three-section summary, one summary note under
`收件箱/采集/` - so the POST answer is already terminal (success or failed with its
concrete reason). `pending` stays reserved for later async flows; `processing` is the
transient state between the entry claim and its terminal update inside one request.

Identity: the article's own canonical link decides where a fetched source files. A
pre-fetch failure (nothing learned yet) files under the submitted link, verbatim; once a
fetch succeeded, both the success and the processing failures file under the canonical
identity, and every later submission re-checks it after fetching, so a short link and
its canonical land on one record and one note.

Issue 07 adds the lifecycle: one additive frontmatter key (`lifecycle:
active|archived|discarded`, `active` by default, and entries written before the key
existed read as active) that is orthogonal to the processing status. Archiving or
discarding moves one entry out of the daily main list without touching its source,
outcome or linked note; restoring flips the key back; `GET /entries` returns every
lifecycle and the view split stays with the frontend. A repeat submission of an archived
or discarded source locates the original record (`created=False`) and never restores,
retries or writes a second note.
"""

import hashlib
import json
import re
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, unquote, urlsplit, urlunsplit

import yaml

STATUSES = ("pending", "processing", "success", "failed")
SOURCES = ("article", "bili")
LIFECYCLES = ("active", "archived", "discarded")
ENTRY_KEYS = ("id", "url", "title", "source", "status", "created_at",
              "summary", "note_path", "error", "lifecycle")

# One request action per lifecycle target; `restore` is the only way back and just
# rewrites the key - it never re-collects or rewrites the summary note.
LIFECYCLE_ACTIONS = {"archive": "archived", "discard": "discarded", "restore": "active"}

# Parameters ad networks append for their own bookkeeping: dropping them cannot change
# which article a link identifies, while anything else (a paginator page, a language
# code...) stays and keeps two articles distinct. The set grows only by well-known
# tracking names, never by guessing.
TRACKING_PARAMS = frozenset({"_ga", "fbclid", "gclid", "igshid", "mc_cid", "mc_eid", "msclkid"})
TRACKING_PREFIXES = ("utm_",)

# Extensions a CMS puts on the file it serves; never part of a title.
PAGE_EXTENSIONS = re.compile(r"\.(html?|xhtml|php|aspx?|jsp)$", re.IGNORECASE)

# Characters Windows filenames cannot carry; the summary note name is a title plus the
# source-identity hash, so a collision on the title cannot collide on the file.
UNSAFE_NAME = re.compile(r"[/\\:*?\"<>|]")

# Issue 01 accepts web articles only; the bili source arrives with the extension seam
# (issue 03). The refusal is a product answer, so it says what will and will not work.
BILI_MESSAGE = "bilibili links are not supported yet: Collect currently accepts web article links only"

# Where summarize's link mode puts collected notes; the same convention, written through
# the Core write boundary because it is outside this plugin's own data directory.
SUMMARY_DIR = "收件箱/采集"

SUMMARY_SYSTEM = (
    "你为 Collect 采集条目总结一篇网页文章。只依据给出的正文与元数据总结，"
    "不加原文没有的内容，不编造作者、日期或事实。回答一个 JSON 对象，"
    "不要输出 JSON 以外的文字，字段：\n"
    "- summary：一句话摘要，不超过 50 字；\n"
    "- points：要点，3 到 5 个字符串的数组，每条形如 \"- **关键词** — 一两句话说明\"，"
    "保留作者原意，不夸大；\n"
    "- questions：值得追问的问题，2 到 4 个字符串的数组，每条以 \"- \" 开头，是问题不是结论；\n"
    "- tags：2 到 5 个概括主题的短标签的数组，来自内容本身。"
)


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
    segment without a known page extension, falling back to the host. Placeholder until
    extraction fills in the real title, or the record's title when the fetch never lands."""
    segments = [segment for segment in parts.path.split("/") if segment]
    if segments:
        leaf = PAGE_EXTENSIONS.sub("", unquote(segments[-1]))
        text = re.sub(r"[-_\s]+", " ", leaf).strip()
        if text:
            return text
    return host


def entry_note(record):
    """The whole note of one collect entry: frontmatter only, no body."""
    props = {key: record.get(key) for key in ENTRY_KEYS}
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
    lifecycle = props.get("lifecycle")
    if lifecycle is None:
        lifecycle = "active"  # entries written before the key existed read as active
    if lifecycle not in LIFECYCLES:
        raise ValueError(f"lifecycle must be one of {', '.join(LIFECYCLES)}")
    created = parse_offset_at(props.get("created_at"), "created_at")
    if created is None:
        raise ValueError("created_at must be an offset ISO timestamp")
    for field in ("summary", "note_path", "error"):
        value = props.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"{field} must be nonempty text or null")
    identity, _, _ = normalize_url(props["url"])
    return {"id": props["id"], "url": props["url"], "title": props["title"],
            "source": props["source"], "status": props["status"],
            "created_at": created.isoformat(),
            "summary": props.get("summary"), "note_path": props.get("note_path"),
            "error": props.get("error"), "lifecycle": lifecycle, "path": path,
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


def _record(identity, url, title, status, *, error=None):
    """One fresh in-memory record; the id and the file name carry the source identity."""
    return {"id": "c-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12],
            "url": url, "title": title, "source": "article", "status": status,
            "created_at": datetime.now().astimezone().isoformat(),
            "summary": None, "note_path": None, "error": error, "lifecycle": "active"}


async def _file_new_entry(vault, record, identity):
    """Create the entry note, or locate the concurrent winner of the same identity.

    The identity string names the note file, so the Core write's `mode="create"`
    existence check - evaluated under the service's own write lock - is the atomic
    dedup: two concurrent submissions of one source produce exactly one note, and the
    loser's refused write falls back to reading the winner."""
    try:
        path = await vault.write(f"{record['id']}.md", entry_note(record))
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


async def _fetch_article(ctx, url):
    """One article_fetch through the extension, as (fetched, reason); exactly one side is None.

    The extension's own failure messages are written for users and pass through as the
    reason; only the tool being absent (extension not enabled) and an unusable answer get
    Collect's wording."""
    try:
        raw = await ctx.call_tool("article_fetch", {"url": url})
    except ValueError as e:
        if str(e).startswith("unknown tool"):
            return None, "文章采集扩展未启用：ark-article 扩展没有提供 article_fetch 工具"
        return None, str(e)
    try:
        fetched = json.loads(raw)
    except json.JSONDecodeError:
        return None, "文章提取失败：article_fetch 返回的不是 JSON"
    if not isinstance(fetched, dict) or not isinstance(fetched.get("markdown"), str) \
            or not fetched["markdown"].strip():
        return None, "文章提取失败：没有取到正文"
    return fetched, None


def _parse_summary(text):
    """The model's JSON answer, validated as a whole; anything malformed is refused."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise ValueError("模型没有按要求返回 JSON 摘要") from None
    if not isinstance(data, dict):
        raise ValueError("模型没有按要求返回 JSON 摘要")
    summary = data.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("模型的摘要缺少一句话总结")
    for field, label in (("points", "要点"), ("questions", "值得追问的问题")):
        items = data.get(field)
        if not isinstance(items, list) or not items \
                or not all(isinstance(item, str) and item.strip() for item in items):
            raise ValueError(f"模型的摘要缺少{label}")
    tags = data.get("tags")
    if not isinstance(tags, list) or not 2 <= len(tags) <= 5 \
            or not all(isinstance(tag, str) and tag.strip() for tag in tags):
        raise ValueError("模型的摘要缺少 2 到 5 个主题标签")
    return {"summary": summary.strip(), "points": [item.strip() for item in data["points"]],
            "questions": [item.strip() for item in data["questions"]],
            "tags": [tag.strip() for tag in data["tags"]]}


async def _summarize(ctx, fetched):
    """One budget-managed model call into the fixed three-section answer, as (data, reason)."""
    prompt = (f"标题：{fetched.get('title') or '（未知）'}\n"
              f"作者：{fetched.get('author') or '（未知）'}\n"
              f"发布时间：{fetched.get('published') or '（未知）'}\n\n正文：\n{fetched['markdown']}")
    try:
        content = await ctx.llm.complete(SUMMARY_SYSTEM, prompt)
        return _parse_summary(content), None
    except ValueError as e:
        return None, f"摘要生成失败：{e}"


def _summary_body(data):
    """The note body, assembled deterministically so the skill's three-section shape holds."""
    return ("## 一句话摘要\n\n" + data["summary"] + "\n\n## 要点\n\n" + "\n".join(data["points"])
            + "\n\n## 值得追问的问题\n\n" + "\n".join(data["questions"]) + "\n")


def _note_name(title, identity):
    """A readable name that still carries the source identity: title, then the identity
    hash - the same 12 hex digits as the entry id - so a same-title different-source
    write cannot collide and `mode="create"` stays an honest guard."""
    safe = UNSAFE_NAME.sub("-", title).strip().strip(".") or "article"
    return f"{safe[:80].rstrip()}-{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:12]}.md"


async def _write_summary_note(ctx, fetched, data, identity, canonical):
    """The summarize-format note through the Core write boundary, as (path, reason).

    `host="plugin:collect"` attributes the write; `mode="create"` refuses an existing
    file instead of overwriting a note collect does not own."""
    props = {"source": canonical, "type": "article",
             "author": fetched.get("author") or "", "published": fetched.get("published") or "",
             "collected": ctx.clock().astimezone().date().isoformat(), "tags": data["tags"]}
    note = f"---\n{yaml.safe_dump(props, sort_keys=False, allow_unicode=True)}---\n\n{_summary_body(data)}"
    path = f"{SUMMARY_DIR}/{_note_name(fetched.get('title') or 'article', identity)}"
    try:
        await ctx.call_tool("write", {"path": path, "content": note, "mode": "create", "host": "plugin:collect"})
    except ValueError as e:
        return None, f"摘要笔记写入失败：{e}"
    return path, None


async def _settle(ctx, entry, status, *, error=None, summary=None, note_path=None):
    """Move a claimed entry to its terminal state inside the same request's operation."""
    await ctx.vault.set_props(f"{entry['id']}.md",
                              {"status": status, "error": error, "summary": summary, "note_path": note_path})
    return {**entry, "status": status, "error": error, "summary": summary, "note_path": note_path}, True


async def set_lifecycle(vault, entry_id, action):
    """Move one entry between lifecycle states, or answer the entry already in the target.

    The lifecycle is one frontmatter key and nothing else: the source, the processing
    outcome and the linked summary note are never touched, so a restore is not a
    re-collect. Refusals (unknown id, unknown action) raise before any write and a
    no-op request (the entry already sits in the target state) writes nothing, so a
    failed or redundant call always leaves the stored state and the git history alone."""
    if not isinstance(entry_id, str) or not entry_id.strip():
        raise ValueError("id must be a collect entry ID")
    target = LIFECYCLE_ACTIONS.get(action) if isinstance(action, str) else None
    if target is None:
        raise ValueError(f"action must be one of {', '.join(LIFECYCLE_ACTIONS)}")
    entry_id = entry_id.strip()
    entry = next((item for item in (await list_entries(vault))["entries"]
                  if item["id"] == entry_id), None)
    if entry is None:
        raise ValueError(f"no collect entry with id {entry_id}")
    if entry["lifecycle"] == target:
        return entry  # already there: no write, no snapshot
    await vault.set_props(f"{entry['id']}.md", {"lifecycle": target})
    return {**entry, "lifecycle": target}


async def submit_entry(ctx, url, title=None):
    """Create and fully process one entry for `url`, or return the entry the source
    already has (`created=False`); duplicates never re-fetch, re-summarize or re-write.

    The dedup sees every lifecycle: a source whose record is archived or discarded
    locates that original record - it is answered as-is, never restored, retried or
    given a second note.

    Order: the submitted link's identity is checked first (the fast dedup), then the
    article is fetched - a fetch failure files the entry under the submitted link,
    verbatim, with the reason. A successful fetch resolves the canonical identity: an
    existing canonical record wins (`created=False`, nothing written), otherwise the
    entry claims the canonical identity first (`mode="create"` race guard), then the
    summary note and the terminal update land - all inside the request's one operation,
    so the POST answer is already success or failed with its concrete reason."""
    identity, host, parts = normalize_url(url)
    if _is_bilibili(host):
        raise ValueError(BILI_MESSAGE)
    display = title
    if display is None:
        display = derived_title(parts, host)
    if not isinstance(display, str) or not display.strip():
        raise ValueError("title must be nonempty text or null")
    display = display.strip()
    existing = await _find(ctx.vault, identity)
    if existing is not None:
        return existing, False

    fetched, reason = await _fetch_article(ctx, url)
    if fetched is None:
        # Nothing was learned about the source: file under the submitted link, verbatim.
        return await _file_new_entry(
            ctx.vault, _record(identity, url.strip(), display, "failed", error=reason), identity)

    canonical = fetched.get("canonical_url") or url
    try:
        canonical_identity, _, _ = normalize_url(canonical)
    except ValueError:
        canonical_identity, canonical = identity, url  # a broken canonical cannot beat the submitted link
    if canonical_identity != identity:
        existing = await _find(ctx.vault, canonical_identity)
        if existing is not None:
            return existing, False  # the canonical source is already collected, in any lifecycle

    entry, created = await _file_new_entry(
        ctx.vault, _record(canonical_identity, canonical, fetched.get("title") or display, "processing"),
        canonical_identity)
    if not created:
        return entry, False  # a concurrent submission claimed this source; its request settles it

    data, reason = await _summarize(ctx, fetched)
    if data is None:
        return await _settle(ctx, entry, "failed", error=reason)
    note_path, reason = await _write_summary_note(ctx, fetched, data, canonical_identity, canonical)
    if note_path is None:
        return await _settle(ctx, entry, "failed", error=reason)
    return await _settle(ctx, entry, "success", summary=data["summary"], note_path=note_path)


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
        record, created = await submit_entry(ctx, data.get("url"), data.get("title"))
        return {"entry": _public(record), "created": created}

    ctx.http("/entries", http_create, method="POST")

    async def http_lifecycle(request):
        try:
            data = await request.json()
        except ValueError:
            raise ValueError("request body must be JSON") from None
        if not isinstance(data, dict):
            raise ValueError("request body must be a JSON object")
        record = await set_lifecycle(ctx.vault, data.get("id"), data.get("action"))
        return {"entry": _public(record)}

    # PATCH matches the tasks convention for a partial modification of one record (id in
    # the body, a whitelisted change key): the plugin route layer matches literal paths,
    # so there is no /entries/{id} template to hang a POST action on either.
    ctx.http("/entries", http_lifecycle, method="PATCH")
