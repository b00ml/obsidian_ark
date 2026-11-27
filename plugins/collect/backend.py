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

Issue 03 wires the bili source in: a Bilibili link routes to the same pipeline shape
through the `ark-bili` extension (`bili_meta`, then `bili_transcript`), and the source
identity is `bili:<BV号>:p<N>` - an unspecified part is part one, so `p=2` is another
record and another note. When no subtitle is usable, the optional local transcription is
started through `bili_transcribe_start`: a started job outlives the request by minutes,
so the entry waits in `pending` with the job id recorded for the service scheduler to
check (`bili_transcribe_status`) - this request never polls - and an unusable transcription
path fails the entry with the concrete reason. Nothing here ever writes a note without
real text behind it.

`PATCH /entries` with `{"id", "action": "retry"}` claims `processing` under the
same lock as the scheduled scan, then re-runs the source's pipeline on the same record.
A concurrent request cannot claim the same attempt twice. The record never
moves: its file and id stay, while a pipeline answer that learns the canonical identity
adopts the canonical url and title into it, exactly as a fresh submission would have
filed them. A pending entry's recorded job is asked before anything else: done text
flows into the shared summarize-and-write tail, a running job keeps the entry pending
with zero writes, and a manual retry can restart a failed or lost job. The scheduled
scan instead persists those failures for the user to retry.

The wait also has a read-only side the view can show the user while it lasts:
`GET /transcribe-status?id=<entry id>` answers one pending entry's recorded job state
(`running` with the extension's own stage and fraction, `done` with the state alone -
the transcript stays in the processing pipeline - `failed` with its reason, `lost`
when the extension no longer knows the job), or `job: null` when there is no live
wait. It writes nothing and commits nothing; the extension's memory is the only state
it touches.

Issue 06 adds the organizing metadata, all Collect-local: the category definitions live
in one reserved note (`categories.md`, a frontmatter-only list - skipped by list_entries
like tasks' own reserved notes), and each entry references at most one category **by
name** (`category: <名|null>`) plus free-form `tags`. Storing the name is the point: a
rename rewrites the definitions and every referencing entry inside one request
operation, so the references keep pointing at the same category with no id mapping to
maintain; a delete only nulls the references - entries, tags and summary notes stay.
`set_meta` (a PATCH action) writes only the keys the request carries (three-state:
value / null / key omitted, per the tasks `changes` convention) and a no-op writes
nothing. All mutating category and meta operations serialize on one in-process lock so
a read-modify-write can never interleave with another; the git snapshot per request
stays the undo boundary, and a refused loser keeps what it read untouched.

Note templates live in one reserved folder inside the plugin's data
directory (`模板/`, visible and editable in the Obsidian file tree; the whole subtree
is skipped by list_entries like the categories.md precedent): a template file is
frontmatter (optional `description`) plus a body of prompt guidance and a note
skeleton, whose `{{source}}`/`{{title}}`/`{{author}}`/`{{published}}` placeholders the
backend replaces mechanically at generation time. The folder is preset on demand - a
missing or empty folder gets the two default templates written (idempotent: existing
files are never overwritten, so user edits stand, and a no-write request lands no
snapshot); the file name minus `.md` is the template name. `GET /templates` lists the
usable ones; `POST /entries` takes an optional `template` (default 简要摘要) that is
recorded on the entry's own frontmatter and rides every later retry; a template that
is still missing at generation time - the folder holds other files, so the user's
curation stands - fails the entry with the concrete reason instead of silently
falling back. One budget-managed model call fills the chosen template and answers
`{"summary", "note", "tags"}`: the one-line summary still lands on the entry, the
filled note body becomes the summary note's body, the six frontmatter fields stay.
"""

import asyncio
import hashlib
import json
import re
from datetime import datetime
from pathlib import PurePosixPath
from urllib.parse import parse_qsl, urlencode, unquote, urlsplit, urlunsplit

import yaml

STATUSES = ("pending", "processing", "success", "failed")
SOURCES = ("article", "bili")
LIFECYCLES = ("active", "archived", "discarded")
ENTRY_KEYS = ("id", "url", "title", "source", "status", "created_at",
              "summary", "note_path", "error", "transcribe_job", "lifecycle",
              "category", "tags", "template")
STATUS_KEYS = ("id", "title", "status", "note_path", "error", "summary")

# The one reserved note holding the category definitions (a frontmatter-only list, in
# creation order); list_entries skips it by name, like tasks skips its own reserved notes.
CATEGORIES_FILE = "categories.md"
CATEGORY_MAX_NAME = 80

# The reserved note-template folder inside the plugin's data directory (issue 09): every
# file under it is a template the user can see and edit in the Obsidian file tree, and
# list_entries skips the whole subtree (the categories.md precedent, widened to a folder).
# The file name minus `.md` is the template name; only top-level `.md` files are listed.
TEMPLATES_DIR = "模板"
DEFAULT_TEMPLATE = "简要摘要"

# Notes in the plugin's data directory that are not entries: the category definitions and the
# catch-up progress of the transcription schedule. A reader that lists entries applies this, so
# it lives here rather than in each reader - a second copy drifts the moment one side changes.
RESERVED_NOTES = (CATEGORIES_FILE, "scheduler.md")


def is_entry_note(name):
    """Whether a top-level `.md` in the data directory is one entry (not a reserved note)."""
    return PurePosixPath(name).name not in RESERVED_NOTES

# Category definitions and per-entry references are read-modify-write pairs (rename
# rewrites definitions plus every referencing entry; set_meta validates against the
# definitions). One process serves one vault (the instance lock), so this in-process
# lock makes those pairs atomic against each other; git snapshots remain per request.
_META_LOCK = asyncio.Lock()

# One request action per lifecycle target; `restore` is the only way back and just
# rewrites the key - it never re-collects or rewrites the summary note. `retry` is a
# PATCH action too, dispatched to the pipeline before this map is consulted.
LIFECYCLE_ACTIONS = {"archive": "archived", "discard": "discarded", "restore": "active"}
RETRY_LIFECYCLE_NAMES = {"archived": "归档", "discarded": "丢弃"}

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

# A BV number inside a bili link's path; case-sensitive, like the extension's own rule.
BVID = re.compile(r"BV[0-9A-Za-z]{10}")

# Hosts whose links route to the bili pipeline: the video site and the two short-link
# hosts the ark-bili extension resolves itself.
BILI_HOSTS = ("bilibili.com", "b23.tv", "bili2233.cn")

# Where summarize's link mode puts collected notes; the same convention, written through
# the Core write boundary because it is outside this plugin's own data directory.
SUMMARY_DIR = "收件箱/采集"
_ENTRY_PIPELINE_LOCK = asyncio.Lock()

# One system prompt for every template (issue 09): the template body - its skeleton and
# the HTML-comment guidance inside it - is the per-template part of the prompt, so the
# old per-source prompts collapsed into this one. The answer keeps the three fields the
# pipeline consumes: the entry's one-line summary, the note body the model filled into
# the template, and the summary note's frontmatter tags.
TEMPLATE_SYSTEM = (
    "你为 Collect 采集条目按给定模板写一篇摘要笔记。只依据给出的素材（网页正文或视频字幕）"
    "与元数据填写，不加素材没有的内容，不编造作者、日期或事实。模板正文里的 HTML 注释是"
    "各小节的填写引导，按引导填写对应小节，成文里不要保留 HTML 注释；模板里的 {{...}} "
    "占位符已被真实值替换，直接沿用。回答一个 JSON 对象，不要输出 JSON 以外的文字，字段：\n"
    "- summary：一句话摘要，不超过 50 字；\n"
    "- note：完整笔记正文（Markdown），按模板的小节结构与 HTML 注释引导填写，忠于素材原意；\n"
    "- tags：2 到 5 个概括主题的短标签的数组，来自内容本身。"
)

# The two preset templates (issue 09), written verbatim when the folder is missing or
# empty. 简要摘要 is the historical default behavior - its skeleton keeps the fixed
# three-section shape the first issues established, so entries made before templates
# existed and entries made with the default read as one continuing form. 详细学习笔记
# is the user-accepted detailed shape: the HTML comments inside each section are the
# fill-in guidance the model is told to follow (and to drop from the finished note).
_PRESET_SUMMARY_BODY = """\
<!-- 面向快速留档的模板：正文按下面三节填写，忠于素材，不夸大。 -->

## 一句话摘要
<!-- 用一句话概括这条内容最核心的结论，不超过 50 字，保留作者原意。 -->

## 要点
<!-- 3 到 5 条，每条形如“- **关键词** — 一两句话说明”；视频素材可以带上字幕里真实出现的时间戳（如 [03:12]）。 -->

## 值得追问的问题
<!-- 2 到 4 个以“- ”开头的追问，是问题不是结论。 -->
"""

_PRESET_STUDY_BODY = """\
链接 {{source}}

# 一句话核心
<!-- 用一句话提炼这条内容最核心的观点或结论，不照抄标题。 -->

## 视频定位
<!-- 先判断内容类型（知识讲解 / 教程技能 / 学习方法 / 观点评论 / 故事叙事 / 对话访谈 / 产品演示 / 经验分享），再用一两句话说明：它主要在做什么、讲给谁听。 -->

## 内容
<!-- 按内容类型选用写法，只写素材真正讲到的东西，没有的小节如实从略，不编造：
- 知识/技术类：核心概念 → 原理机制 → 结构对比 → 关键数据或案例；
- 教程/技能类：前置条件 → 分步操作 → 参数工具 → 常见坑 → 验证结果；
- 学习方法类：整体框架 → 具体方法 → 量化标准与工具 → 实操练习 → 避坑；
- 观点/评论类：立场 → 主要论据 → 反驳与回应 → 结论/建议；
- 故事/叙事类：人物背景 → 冲突或转折 → 关键事件 → 结局与寓意；
- 对话/访谈类：受访者 → 核心议题 → 金句观点 → 可执行要点。 -->

## 核心内容
<!-- 提炼这条内容真正的主干：它在讲什么、论证或演示了什么，按上面选定的结构展开。 -->

## 关键细节 / 方法步骤
<!-- 记下可操作的部分：具体步骤、参数、工具、数据或案例细节，保留素材里的原话术语与数字。 -->

## 刻意记下来的好句子 / 结论
<!-- 摘录值得原样记下的句子（注明是素材原文），以及作者给出的结论或建议。 -->
"""

PRESET_TEMPLATES = {
    "简要摘要": "---\ndescription: 快速留档：一句话摘要、要点与追问\n---\n\n" + _PRESET_SUMMARY_BODY,
    "详细学习笔记": "---\ndescription: 详细学习笔记：定位、内容拆解与值得记的句子\n---\n\n" + _PRESET_STUDY_BODY,
}


def _host_is(host, domain):
    return host == domain or host.endswith("." + domain)


def _is_bilibili(host):
    return any(_host_is(host, h) for h in BILI_HOSTS)


def _bvid_in(path):
    found = BVID.search(path)
    return found.group(0) if found else None


def _p_in(query):
    """The `p` query parameter as a positive int, or None when absent or unusable.

    An unspecified, non-numeric or non-positive `p` is no part at all: the pipeline then
    works on part one, per the identity rule that no part means part one."""
    for key, value in parse_qsl(query, keep_blank_values=True):
        if key == "p":
            try:
                page = int(value)
            except ValueError:
                return None
            return page if page >= 1 else None
    return None


def _url_page(parts, host):
    """The part a bili link asks for, honored only on the video site itself.

    A short link's query is dropped by the extension's own short-link resolution, so a
    `p` there cannot be honored and the resolved video's part one is used."""
    return _p_in(parts.query) if _host_is(host, "bilibili.com") else None


def bili_identity(url):
    """The stable identity of a bili link: `bili:<BV号>:p<N>`, with no part meaning part one.

    The BV in the link's path and the `p` query decide it; tracking parameters and the
    fragment are ignored, like on article links. A bili link with no BV in it - a short
    link that has not been resolved yet - has learned nothing, so the normalized link
    itself is the identity, the same rule as an article's pre-fetch failure; once meta
    resolves it, the canonical BV identity takes over and later submissions re-check it."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").strip().lower()
    if not _is_bilibili(host):
        return normalize_url(url)[0]
    bvid = _bvid_in(parts.path)
    if bvid is None:
        return normalize_url(url)[0]
    return f"bili:{bvid}:p{_url_page(parts, host) or 1}"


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
    # the transcription job a pending entry waits on (issue 04); entries written before
    # the key existed - and every non-pending entry - carry no key or null and parse fine
    job = props.get("transcribe_job")
    if job is not None and (not isinstance(job, str) or not job.strip()):
        raise ValueError("transcribe_job must be nonempty text or null")
    # the organizing metadata (issue 06): a category is a reference stored by name, tags
    # are free-form vocabulary; entries written before the keys existed parse as unset
    category = props.get("category")
    if category is not None and (not isinstance(category, str) or not category.strip()):
        raise ValueError("category must be nonempty text or null")
    tags = props.get("tags")
    if tags is None:
        tags = []
    elif not isinstance(tags, list) or not all(isinstance(tag, str) and tag.strip() for tag in tags):
        raise ValueError("tags must be a list of nonempty strings or null")
    # the note template this entry generates with (issue 09): entries written before the
    # key existed read as the default, so a legacy retry keeps the historical shape
    template = props.get("template")
    if template is None:
        template = DEFAULT_TEMPLATE
    if not isinstance(template, str) or not template.strip():
        raise ValueError("template must be nonempty text or null")
    template = template.strip()
    if props["source"] == "bili":
        identity = bili_identity(props["url"])
    else:
        identity = normalize_url(props["url"])[0]
    return {"id": props["id"], "url": props["url"], "title": props["title"],
            "source": props["source"], "status": props["status"],
            "created_at": created.isoformat(),
            "summary": props.get("summary"), "note_path": props.get("note_path"),
            "error": props.get("error"), "transcribe_job": job,
            "lifecycle": lifecycle, "category": category, "tags": tags,
            "template": template, "path": path,
            "_identity": identity, "_created": created}


def _public(entry):
    """The public answer for one entry: the record fields, none of the internal keys."""
    return {key: value for key, value in entry.items() if not key.startswith("_")}


async def list_entries(vault):
    """Every parsable entry note plus the problems of the rest; the files are the authority.

    Newest first (the collection's natural reading order), ties by stable ID. Two notes
    claiming one normalized source hide each other and land in problems, like duplicate
    task IDs: the conflict is the problem, not one of the two notes. The reserved
    template folder (issue 09) is skipped as a whole subtree, the categories.md
    precedent widened to a folder: templates are prompts the user curates, never
    entries and never problems."""
    records, problems, duplicate = {}, [], set()
    for path in vault.paths():
        if not is_entry_note(path):
            continue  # category definitions and scheduler progress are not entries
        if vault.relative(path).startswith(f"{TEMPLATES_DIR}/"):
            continue  # the reserved note templates: same reserved-name treatment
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


async def _entry_by_id(vault, entry_id):
    """One stored entry by its id, or None when no record carries it.

    The id is the record the user has seen; the lookup re-reads the library like every
    other mutation, so the files stay the authority."""
    return next((item for item in (await list_entries(vault))["entries"]
                 if item["id"] == entry_id), None)


def _record(identity, url, title, status, *, error=None, source="article",
            template=DEFAULT_TEMPLATE):
    """One fresh in-memory record; the id and the file name carry the source identity."""
    return {"id": "c-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12],
            "url": url, "title": title, "source": source, "status": status,
            "created_at": datetime.now().astimezone().isoformat(),
            "summary": None, "note_path": None, "error": error, "transcribe_job": None,
            "lifecycle": "active", "category": None, "tags": [], "template": template}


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
    Collect's wording. The bili helpers below follow the same shape."""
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


def _meta_text(meta, key):
    """One bili_meta field as display text; missing or non-text means empty, not an error."""
    value = meta.get(key)
    return value.strip() if isinstance(value, str) else ""


async def _bili_meta(ctx, url):
    """One bili_meta through the extension, as (meta, reason); exactly one side is None.

    The BV number and the page list are the fields the identity and the part validation
    are built on, so an answer without them is not a usable answer."""
    try:
        raw = await ctx.call_tool("bili_meta", {"url": url})
    except ValueError as e:
        if str(e).startswith("unknown tool"):
            return None, "视频采集扩展未启用：ark-bili 扩展没有提供 bili_meta 工具"
        return None, str(e)
    try:
        meta = json.loads(raw)
    except json.JSONDecodeError:
        return None, "视频信息获取失败：bili_meta 返回的不是 JSON"
    if not isinstance(meta, dict) or not _meta_text(meta, "bvid") \
            or not isinstance(meta.get("pages"), list) or not meta["pages"]:
        return None, "视频信息获取失败：bili_meta 没有返回视频信息"
    return meta, None


async def _bili_transcript(ctx, url, page):
    """One bili_transcript through the extension, as (text, reason); exactly one side is None.

    No usable subtitle is the tool's normal `failure` answer, not an error: its own
    reason - and the login notes it may carry - pass through unchanged."""
    try:
        raw = await ctx.call_tool("bili_transcript", {"url": url, "page": page})
    except ValueError as e:
        if str(e).startswith("unknown tool"):
            return None, "视频采集扩展未启用：ark-bili 扩展没有提供 bili_transcript 工具"
        return None, str(e)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None, "字幕获取失败：bili_transcript 返回的不是 JSON"
    text = data.get("transcript") if isinstance(data, dict) else None
    if isinstance(text, str) and text.strip():
        return text, None
    failure = data.get("failure") if isinstance(data, dict) else None
    return None, failure if isinstance(failure, str) and failure.strip() \
        else "字幕获取失败：bili_transcript 没有返回可用字幕"


async def _bili_transcribe_start(ctx, url, page):
    """One bili_transcribe_start through the extension, as (job, reason).

    A started job is returned at once and runs for minutes in the extension process;
    Collect records its id and never polls it inside the request."""
    try:
        raw = await ctx.call_tool("bili_transcribe_start", {"url": url, "page": page})
    except ValueError as e:
        if str(e).startswith("unknown tool"):
            return None, "视频采集扩展未启用：ark-bili 扩展没有提供 bili_transcribe_start 工具"
        return None, str(e)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None, "转写任务启动失败：bili_transcribe_start 返回的不是 JSON"
    job = data.get("job") if isinstance(data, dict) else None
    if not isinstance(job, str) or not job.strip():
        return None, "转写任务启动失败：bili_transcribe_start 没有返回任务号"
    return job, None


async def _bili_transcribe_status(ctx, job):
    """One bili_transcribe_status through the extension, as (report, reason).

    A job unknown to the extension - it restarted and lost its in-memory jobs - is the
    tool's error, not a crash: the caller reads the reason and restarts the job."""
    try:
        raw = await ctx.call_tool("bili_transcribe_status", {"job": job})
    except ValueError as e:
        if str(e).startswith("unknown tool"):
            return None, "视频采集扩展未启用：ark-bili 扩展没有提供 bili_transcribe_status 工具"
        return None, str(e)
    try:
        report = json.loads(raw)
    except json.JSONDecodeError:
        return None, "转写进度查询失败：bili_transcribe_status 返回的不是 JSON"
    if not isinstance(report, dict) or not isinstance(report.get("state"), str):
        return None, "转写进度查询失败：bili_transcribe_status 没有返回任务状态"
    return report, None


async def ensure_templates(vault):
    """Preset the template folder when it is missing or empty; the answer lists what was written.

    The two default templates make the documented default behavior - the three-section
    quick summary - available on a fresh vault without the view having run first. The
    seeding is idempotent: any template file already inside the folder means the user's
    curation stands (a preset they edited or trimmed is never re-written), so a request
    that seeds nothing lands no snapshot."""
    present = [vault.relative(path) for path in vault.paths()
               if PurePosixPath(vault.relative(path)).parts[:1] == (TEMPLATES_DIR,)]
    if present:
        return []
    written = []
    for name, text in PRESET_TEMPLATES.items():
        rel = f"{TEMPLATES_DIR}/{name}.md"
        await vault.write(rel, text)
        written.append(rel)
    return written


async def list_templates(vault):
    """The usable templates as `{name, description}` pairs, name-sorted.

    Only a top-level `.md` file directly inside the folder is a template (the file name
    minus `.md` is the name; nothing recurses). Decision, kept honest on both sides: a
    file that cannot be read, lacks frontmatter, or has no usable body is skipped
    rather than reported - the list only offers what generation can actually consume,
    and a half-written template the user is editing never surfaces as a fake option or
    a problem row."""
    found = []
    for path in vault.paths():
        rel = PurePosixPath(vault.relative(path))
        if len(rel.parts) != 2 or rel.parts[0] != TEMPLATES_DIR or not rel.name.endswith(".md"):
            continue
        try:
            props, body = _split(await vault.read(rel.as_posix()))
        except (ValueError, yaml.YAMLError, OSError):
            continue
        if not body.strip():
            continue
        description = props.get("description")
        found.append({"name": rel.name[:-3], "description":
                      description.strip() if isinstance(description, str) and description.strip() else None})
    return sorted(found, key=lambda item: item["name"])


async def _load_template(ctx, name):
    """One template's body by name, as (body, reason); exactly one side is None.

    A failed read presets the folder once and retries: a fresh vault that never met the
    view still finds the defaults on its first submission. A template that is still
    missing after that - the folder holds other files, so the user's curation stands -
    fails the entry with the concrete reason instead of silently falling back to a
    default; the same honesty covers a broken or emptied template file."""
    path = f"{TEMPLATES_DIR}/{name}.md"
    text = None
    try:
        text = await ctx.vault.read(path)
    except ValueError:
        if path in await ensure_templates(ctx.vault):
            text = await ctx.vault.read(path)
    if text is None:
        return None, f"笔记模板缺失：{path} 不存在，请在 Vault 的 collect 数据目录「{TEMPLATES_DIR}/」里创建它"
    try:
        _, body = _split(text)
    except (ValueError, yaml.YAMLError):
        return None, f"笔记模板格式损坏：{path} 需要 frontmatter 加正文的模板格式"
    if not body.strip():
        return None, f"笔记模板为空：{path} 没有可填写的骨架"
    return body, None


def _fill_placeholders(body, values):
    """Mechanical `{{key}}` replacement over the template body; an unknown value reads （未知）."""
    def replace(match):
        return values.get(match.group(1)) or "（未知）"
    return re.sub(r"\{\{\s*(source|title|author|published)\s*\}\}", replace, body)


def _template_prompt(name, body, title, author, published, source, text, material_label):
    filled = _fill_placeholders(body, {"source": source, "title": title,
                                       "author": author, "published": published})
    return (f"笔记模板「{name}」（{{...}} 占位符已替换为真实值）：\n{filled}\n\n"
            f"标题：{title or '（未知）'}\n"
            f"作者：{author or '（未知）'}\n"
            f"发布时间：{published or '（未知）'}\n\n"
            f"{material_label}：\n{text}")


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
    note = data.get("note")
    if not isinstance(note, str) or not note.strip():
        raise ValueError("模型的摘要缺少按模板填写的笔记正文")
    tags = data.get("tags")
    if not isinstance(tags, list) or not 2 <= len(tags) <= 5 \
            or not all(isinstance(tag, str) and tag.strip() for tag in tags):
        raise ValueError("模型的摘要缺少 2 到 5 个主题标签")
    return {"summary": summary.strip(), "note": note.strip(),
            "tags": [tag.strip() for tag in data["tags"]]}


async def _summarize(ctx, prompt):
    """One budget-managed model call into the template-filled answer, as (data, reason)."""
    try:
        content = await ctx.llm.complete(TEMPLATE_SYSTEM, prompt)
        return _parse_summary(content), None
    except ValueError as e:
        return None, f"摘要生成失败：{e}"


def _note_name(title, identity, fallback):
    """A readable name that still carries the source identity: title, then the identity
    hash - the same 12 hex digits as the entry id - so a same-title different-source
    write cannot collide and `mode="create"` stays an honest guard."""
    safe = UNSAFE_NAME.sub("-", title).strip().strip(".") or fallback
    return f"{safe[:80].rstrip()}-{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:12]}.md"


async def _summary_exists(ctx, entry):
    filename = _note_name(
        entry["title"], entry["_identity"], "article" if entry["source"] == "article" else "video"
    )
    path = f"{SUMMARY_DIR}/{filename}"
    try:
        await ctx.call_tool("read", {"path": path})
    except ValueError as e:
        if str(e).startswith(f"note not found: {path}"):
            return False
        raise
    return True


async def _write_summary_note(ctx, data, identity, canonical, *, kind, title, author, published, fallback):
    """The summary note through the Core write boundary, as (path, reason).

    The body is the model's template-filled note (issue 09); the six frontmatter fields
    stay the summarize convention. `kind` is the note type the skill's link mode
    records (`article` or `video`); `host="plugin:collect"` attributes the write;
    `mode="create"` refuses an existing file instead of overwriting a note collect does
    not own."""
    props = {"source": canonical, "type": kind, "author": author, "published": published,
             "collected": ctx.clock().astimezone().date().isoformat(), "tags": data["tags"]}
    note = f"---\n{yaml.safe_dump(props, sort_keys=False, allow_unicode=True)}---\n\n{data['note']}\n"
    path = f"{SUMMARY_DIR}/{_note_name(title, identity, fallback)}"
    try:
        await ctx.call_tool("write", {"path": path, "content": note, "mode": "create", "host": "plugin:collect"})
    except ValueError as e:
        return None, f"摘要笔记写入失败：{e}"
    return path, None


async def _finish_article(ctx, entry, fetched, identity, canonical, adopt=None):
    """The shared summarize-and-write tail of the article pipeline: the entry's template
    fills one model call, one summary note, the success settle.

    `adopt` rides every settle when given (the retry path's canonical), and stays None
    on the fresh-submission path, where the record was already filed under the canonical
    identity - the settled fields come out identical either way."""
    name = entry.get("template") or DEFAULT_TEMPLATE
    body, reason = await _load_template(ctx, name)
    if body is None:
        return await _settle(ctx, entry, "failed", error=reason, adopt=adopt)
    title = fetched.get("title") or ""
    author = fetched.get("author") or ""
    published = fetched.get("published") or ""
    data, reason = await _summarize(ctx, _template_prompt(
        name, body, title, author, published, canonical, fetched["markdown"], "正文"))
    if data is None:
        return await _settle(ctx, entry, "failed", error=reason, adopt=adopt)
    note_path, reason = await _write_summary_note(
        ctx, data, identity, canonical, kind="article", title=title,
        author=author, published=published, fallback="article")
    if note_path is None:
        return await _settle(ctx, entry, "failed", error=reason, adopt=adopt)
    return await _settle(ctx, entry, "success", summary=data["summary"], note_path=note_path, adopt=adopt)


async def _finish_video(ctx, entry, meta, text, identity, canonical, adopt=None):
    """The shared summarize-and-write tail of the bili pipeline: the entry's template
    fills one model call, one summary note, the success settle.

    `adopt` rides every settle when given (the retry path's resolved canonical), and
    stays None on the fresh-submission path, where the record was already filed under
    the resolved identity."""
    name = entry.get("template") or DEFAULT_TEMPLATE
    body, reason = await _load_template(ctx, name)
    if body is None:
        return await _settle(ctx, entry, "failed", error=reason, adopt=adopt)
    title = _meta_text(meta, "title")
    author = _meta_text(meta, "author")
    published = _meta_text(meta, "published")[:10]
    data, reason = await _summarize(ctx, _template_prompt(
        name, body, title, author, published, canonical, text, "字幕"))
    if data is None:
        return await _settle(ctx, entry, "failed", error=reason, adopt=adopt)
    note_path, reason = await _write_summary_note(
        ctx, data, identity, canonical, kind="video", title=title,
        author=author, published=published, fallback="video")
    if note_path is None:
        return await _settle(ctx, entry, "failed", error=reason, adopt=adopt)
    return await _settle(ctx, entry, "success", summary=data["summary"], note_path=note_path, adopt=adopt)


async def _settle(ctx, entry, status, *, error=None, summary=None, note_path=None,
                  transcribe_job=None, adopt=None):
    """Move a claimed entry to its terminal state inside the same request's operation.

    `transcribe_job` is written only when given: a started or restarted job rides a
    pending settle, and a spent job stays on the record as provenance rather than being
    wiped by the success that consumed it. `adopt` is the (identity, url, title) a
    retry's fetch or meta answered with: the record adopts the canonical url and title
    without moving its file, so the id the user has seen stays while the identity dedup
    follows the canonical from then on."""
    props = {"status": status, "error": error, "summary": summary, "note_path": note_path}
    record = {**entry, "status": status, "error": error, "summary": summary, "note_path": note_path}
    if transcribe_job is not None:
        props["transcribe_job"] = transcribe_job
        record["transcribe_job"] = transcribe_job
    if adopt is not None:
        identity, url, title = adopt
        props.update({"url": url, "title": title})
        record.update({"url": url, "title": title, "_identity": identity})
    await ctx.vault.set_props(f"{entry['id']}.md", props)
    return record  # the settled record; the submit pipeline pairs it with created=True


async def _resume_transcriptions(ctx):
    """Observe waiting jobs outside the claim lock; only the original job may settle."""
    for entry in (await list_entries(ctx.vault))["entries"]:
        job = entry.get("transcribe_job")
        if (entry["source"], entry["status"]) != ("bili", "pending") or not job:
            continue
        report, reason = await _bili_transcribe_status(ctx, job)
        if report is not None and report["state"] == "running":
            continue
        if (current := await _claim_entry(ctx, entry)) is None:
            continue
        if _completed_transcript(report) is not None:
            await _retry_bili(ctx, current, report, reason)
        else:
            failure = _transcription_failure(report, reason)
            await _settle(ctx, current, "failed", error=f"本地转写失败：{failure}；可手动重试")


async def _claim_entry(ctx, observed):
    """Serialize Collect claims and lifecycle changes, not extension calls or model work.

    Core's operation lock protects writes in flight, but doesn't compare properties
    after another operation commits. Compare the observed job and state under the same
    lock as our claim so even a late failure can't overwrite a completed/new attempt.
    """
    async with _ENTRY_PIPELINE_LOCK:
        current = await _entry_by_id(ctx.vault, observed["id"])
        if (current is None or current["lifecycle"] != observed["lifecycle"]
                or current["status"] != observed["status"]
                or current["transcribe_job"] != observed["transcribe_job"]):
            return None
        await ctx.vault.set_props(f"{current['id']}.md", {"status": "processing"})
        return current


async def retry_entry(ctx, entry_id):
    """Retry one failed or pending entry on its own record."""
    if not isinstance(entry_id, str) or not entry_id.strip():
        raise ValueError("id must be a collect entry ID")
    entry_id = entry_id.strip()
    entry = await _entry_by_id(ctx.vault, entry_id)
    if entry is None:
        raise ValueError(f"no collect entry with id {entry_id}")
    if entry["lifecycle"] in RETRY_LIFECYCLE_NAMES:
        raise ValueError(f"条目已{RETRY_LIFECYCLE_NAMES[entry['lifecycle']]}，恢复后才能重试")
    if entry["status"] == "success":
        raise ValueError("条目已成功采集，无需重试")
    if entry["status"] == "processing":
        raise ValueError("条目正在处理中，请等待本次处理完成再试")
    if await _summary_exists(ctx, entry):
        raise ValueError("预期的摘要笔记已存在，未重新生成或覆盖；请先检查并手动关联或处理该笔记")
    report, reason = None, None
    if entry["source"] == "bili" and entry.get("transcribe_job"):
        report, reason = await _bili_transcribe_status(ctx, entry["transcribe_job"])
        if report is not None and report["state"] == "running":
            return {**entry, "_transcribing": True}
    try:
        current = await _claim_entry(ctx, entry)
    except ValueError as e:
        raise ValueError(f"重试未启动：{e}") from e
    if current is None:
        latest = await _entry_by_id(ctx.vault, entry_id)
        if latest is not None and latest["status"] == "processing":
            raise ValueError("条目正在处理中，请等待本次处理完成再试")
        raise ValueError("条目状态已变化，请刷新后再试")
    if current["source"] == "bili":
        return await _retry_bili(ctx, current, report, reason)
    return await _retry_article(ctx, current)


async def _retry_article(ctx, entry):
    """Re-run the article pipeline for one failed entry, on its own record.

    The re-fetch answers first: a fetch failure keeps the record as-is with the fresh
    reason, while a fetched canonical is adopted into the record unless another entry
    already owns that source - then the retry fails with the concrete reason instead of
    building a second note. The summarize-and-write tail is the fresh pipeline's own."""
    fetched, reason = await _fetch_article(ctx, entry["url"])
    if fetched is None:
        # Nothing was learned beyond the reason: the record and its link stay as they are.
        return await _settle(ctx, entry, "failed", error=reason)
    canonical = fetched.get("canonical_url") or entry["url"]
    try:
        canonical_identity, _, _ = normalize_url(canonical)
    except ValueError:
        canonical_identity, canonical = entry["_identity"], entry["url"]  # a broken canonical cannot beat the record
    other = await _find(ctx.vault, canonical_identity)
    if other is not None and other["id"] != entry["id"]:
        return await _settle(ctx, entry, "failed",
                             error=f"该来源已由另一条采集条目（{other['id']}）采集，不再重复生成摘要")
    adopt = (canonical_identity, canonical, fetched.get("title") or entry["title"])
    return await _finish_article(ctx, entry, fetched, canonical_identity, canonical, adopt)


def _completed_transcript(report):
    if report is not None and report["state"] == "done":
        text = report.get("transcript")
        if isinstance(text, str) and text.strip():
            return text
    return None


def _transcription_failure(report, reason):
    failure = report.get("failure") if report is not None else None
    return reason or failure or "任务没有返回可用文本"


async def _retry_bili(ctx, entry, report, status_reason):
    """Resolve video metadata and reuse the observed transcript, or restart on manual retry."""
    meta, reason = await _bili_meta(ctx, entry["url"])
    if meta is None:
        return await _settle(ctx, entry, "failed", error=reason)
    bvid = _meta_text(meta, "bvid")
    parts = urlsplit(entry["url"])
    page = _url_page(parts, (parts.hostname or "").strip().lower()) or 1
    pages = meta["pages"]
    if not 1 <= page <= len(pages):
        # the record keeps its requested part identity, like the fresh pipeline's filing
        identity = f"bili:{bvid}:p{page}"
        return await _settle(ctx, entry, "failed",
                             error=f"分 P 不存在：链接请求第 {page} 个分 P，该视频共有 {len(pages)} 个分 P",
                             adopt=(identity, f"https://www.bilibili.com/video/{bvid}?p={page}",
                                    _meta_text(meta, "title") or entry["title"]))
    identity = f"bili:{bvid}:p{page}"  # meta's BV and the record's own part are the authority
    other = await _find(ctx.vault, identity)
    if other is not None and other["id"] != entry["id"]:
        return await _settle(ctx, entry, "failed",
                             error=f"该来源已由另一条采集条目（{other['id']}）采集，不再重复生成摘要")
    video_url = f"https://www.bilibili.com/video/{bvid}"  # the part rides the explicit `page`
    canonical = video_url + (f"?p={page}" if page > 1 else "")
    adopt = (identity, canonical, _meta_text(meta, "title") or entry["title"])

    if entry.get("transcribe_job"):
        if (text := _completed_transcript(report)) is not None:
            return await _finish_video(ctx, entry, meta, text, identity, canonical, adopt)
        failure = _transcription_failure(report, status_reason)
        job, start_reason = await _bili_transcribe_start(ctx, video_url, page)
        if job is None:
            return await _settle(ctx, entry, "failed",
                                 error=f"本地转写失败：{failure}；重新启动转写失败：{start_reason}", adopt=adopt)
        return await _settle(ctx, entry, "pending", transcribe_job=job, adopt=adopt,
                             error=f"上次转写未完成（{failure}）；已重新启动（任务 {job}），完成后自动生成摘要")

    text, reason = await _bili_transcript(ctx, video_url, page)
    if text is None:
        job, start_reason = await _bili_transcribe_start(ctx, video_url, page)
        if job is None:
            return await _settle(ctx, entry, "failed",
                                 error=f"没有可用字幕：{reason}；{start_reason}", adopt=adopt)
        return await _settle(ctx, entry, "pending", transcribe_job=job, adopt=adopt,
                             error=f"本地转写已启动（任务 {job}），完成后自动生成摘要")
    return await _finish_video(ctx, entry, meta, text, identity, canonical, adopt)


async def set_lifecycle(vault, entry_id, action):
    async with _ENTRY_PIPELINE_LOCK:
        return await _set_lifecycle_locked(vault, entry_id, action)


async def _set_lifecycle_locked(vault, entry_id, action):
    """Move one entry between lifecycle states, or answer the entry already in the target.

    The lifecycle is one frontmatter key and nothing else: the source, the processing
    outcome and the linked summary note are never touched, so a restore is not a
    re-collect. Refusals (unknown id, unknown action) raise before any write and a
    no-op request (the entry already sits in the target state) writes nothing, so a
    failed or redundant call always leaves the stored state and the git history alone.
    The `retry` action never reaches here: the PATCH route dispatches it to
    `retry_entry`, whose pipeline runs inside its request's own operation."""
    if not isinstance(entry_id, str) or not entry_id.strip():
        raise ValueError("id must be a collect entry ID")
    target = LIFECYCLE_ACTIONS.get(action) if isinstance(action, str) else None
    if target is None:
        raise ValueError(f"action must be one of {', '.join(LIFECYCLE_ACTIONS)}, retry")
    entry_id = entry_id.strip()
    entry = await _entry_by_id(vault, entry_id)
    if entry is None:
        raise ValueError(f"no collect entry with id {entry_id}")
    if entry["lifecycle"] == target:
        return entry  # already there: no write, no snapshot
    await vault.set_props(f"{entry['id']}.md", {"lifecycle": target})
    return {**entry, "lifecycle": target}


def parse_meta_name(value, field):
    """One category name: nonempty text, bounded length; refused rather than guessed.

    Whitespace around a typed name is trimmed so a UI typo cannot fork a category into
    two spellings; the inner text is kept verbatim. `all` is an ordinary legal name."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be nonempty text")
    name = value.strip()
    if len(name) > CATEGORY_MAX_NAME:
        raise ValueError(f"{field} must be at most {CATEGORY_MAX_NAME} characters")
    return name


def parse_tags(value, field):
    """Nonempty distinct strings in order, refused rather than guessed; `field` names it in errors.

    Values are kept verbatim - never stripped or rewritten - so a hand-written
    vocabulary survives exactly as the user spelled it; only blank (whitespace-only)
    elements and non-string elements are refused. null means "not provided" (the
    three-state convention: value / null / key omitted), an empty list is valid and
    means "no tags"."""
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list of nonempty strings or null")
    tags = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{field} must be a list of nonempty strings or null")
        if item not in tags:
            tags.append(item)
    return tags


def parse_category_ref(value):
    """One entry-side category reference for set_meta: null clears, a name must be text.

    Whether the name exists is checked against the definitions (inside the meta lock),
    not here - this only refuses a reference that could never name anything."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("category must be nonempty text or null")
    return value.strip()


def categories_note(names):
    """The whole definitions note: frontmatter only, no body."""
    props = {"categories": list(names)}
    return f"---\n{yaml.safe_dump(props, sort_keys=False, allow_unicode=True)}---\n"


async def load_categories(vault):
    """The stored category names in list order, or none when the file does not exist yet.

    A missing file is the never-created state, not an error, so existence is settled by
    the same directory listing `list_entries` walks - never by matching an error
    message; a present but malformed one raises - the definitions are data the user
    curates, and silently reading a broken file as empty would invite a save that
    wipes it."""
    if not any(vault.relative(path) == CATEGORIES_FILE for path in vault.paths()):
        return []
    text = await vault.read(CATEGORIES_FILE)
    props, _ = _split(text)
    names = props.get("categories")
    if names is None:
        return []
    if not isinstance(names, list) or not all(isinstance(name, str) and name.strip() for name in names):
        raise ValueError("categories must be a list of nonempty strings")
    return names


async def save_categories(vault, names):
    """Rewrite the whole definitions note; the list is small, the file is the authority."""
    await vault.write(CATEGORIES_FILE, categories_note(names), mode="overwrite")


async def create_category(vault, value):
    """Append one category name, or refuse a duplicate; creation order is the list order."""
    async with _META_LOCK:
        name = parse_meta_name(value, "name")
        names = await load_categories(vault)
        if name in names:
            raise ValueError(f"分类已存在：{name}")
        names.append(name)
        await save_categories(vault, names)
        return names


async def rename_category(vault, old_value, new_value):
    """Rename one category in place, following every entry reference in the same operation.

    Storing references by name makes this the whole rename: rewrite the definitions,
    then rewrite the one frontmatter key on each referencing entry - all inside this
    request's one operation, so the snapshot that lands is the complete rename. A
    rename to the same name is an honest no-op; a rename onto another category or
    from an unknown name is refused before any write."""
    async with _META_LOCK:
        old = parse_meta_name(old_value, "from")
        new = parse_meta_name(new_value, "to")
        names = await load_categories(vault)
        if old not in names:
            raise ValueError(f"没有名为「{old}」的分类")
        if new == old:
            return names  # nothing to change: no write, no snapshot
        if new in names:
            raise ValueError(f"分类已存在：{new}")
        names = [new if item == old else item for item in names]
        await save_categories(vault, names)
        for entry in (await list_entries(vault))["entries"]:
            if entry["category"] == old:
                await vault.set_props(f"{entry['id']}.md", {"category": new})
        return names


async def delete_category(vault, value):
    """Remove one category: the definition goes, referencing entries fall back to unset.

    Deleting is not deleting entries: the entries, their tags and their notes stay -
    only the one frontmatter key is nulled, inside the same operation as the
    definitions rewrite."""
    async with _META_LOCK:
        name = parse_meta_name(value, "name")
        names = await load_categories(vault)
        if name not in names:
            raise ValueError(f"没有名为「{name}」的分类")
        names = [item for item in names if item != name]
        await save_categories(vault, names)
        for entry in (await list_entries(vault))["entries"]:
            if entry["category"] == name:
                await vault.set_props(f"{entry['id']}.md", {"category": None})
        return names


async def set_meta(vault, entry_id, changes):
    """Set an entry's organizing metadata, writing only the keys the request carried.

    `changes` maps a key present in the request body to its parsed value (`category`:
    a name or None to clear; `tags`: a parsed list). An entry unknown, a category not
    in the definitions - all refusals raise before any write. When the new values
    already sit on the record the request is a no-op: no write, no snapshot."""
    async with _META_LOCK:
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ValueError("id must be a collect entry ID")
        entry_id = entry_id.strip()
        entry = await _entry_by_id(vault, entry_id)
        if entry is None:
            raise ValueError(f"no collect entry with id {entry_id}")
        props = {}
        if "category" in changes:
            name = changes["category"]
            if name is not None and name not in await load_categories(vault):
                raise ValueError(f"没有名为「{name}」的分类，请先创建")
            if entry["category"] != name:
                props["category"] = name
        if "tags" in changes and entry["tags"] != changes["tags"]:
            props["tags"] = changes["tags"]
        if not props:
            return entry  # nothing to change: no write, no snapshot
        await vault.set_props(f"{entry_id}.md", props)
        return {**entry, **props}


def parse_template_name(value):
    """One note-template name from the POST body: absent/null means the default; a
    non-string or blank name is refused like the other submission fields."""
    if value is None:
        return DEFAULT_TEMPLATE
    if not isinstance(value, str) or not value.strip():
        raise ValueError("template must be nonempty text or null")
    return value.strip()


async def submit_entry(ctx, url, title=None, template=None):
    """Create and fully process one entry for `url`, or return the entry the source
    already has (`created=False`); duplicates never re-fetch, re-summarize or re-write.

    The dedup sees every lifecycle: a source whose record is archived or discarded
    locates that original record - it is answered as-is, never restored, retried or
    given a second note. A bili link routes to `_submit_bili`; everything below is the
    article pipeline. The chosen note template (issue 09, default 简要摘要) is recorded
    on the entry at creation and rides every later retry.

    Order: the submitted link's identity is checked first (the fast dedup), then the
    article is fetched - a fetch failure files the entry under the submitted link,
    verbatim, with the reason. A successful fetch resolves the canonical identity: an
    existing canonical record wins (`created=False`, nothing written), otherwise the
    entry claims the canonical identity first (`mode="create"` race guard), then the
    summary note and the terminal update land - all inside the request's one operation,
    so the POST answer is already success or failed with its concrete reason."""
    identity, host, parts = normalize_url(url)
    display = title
    if display is None:
        display = derived_title(parts, host)
    if not isinstance(display, str) or not display.strip():
        raise ValueError("title must be nonempty text or null")
    display = display.strip()
    template = parse_template_name(template)
    if _is_bilibili(host):
        return await _submit_bili(ctx, url, parts, host, display, template)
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
        ctx.vault, _record(canonical_identity, canonical, fetched.get("title") or display, "processing",
                           template=template),
        canonical_identity)
    if not created:
        return entry, False  # a concurrent submission claimed this source; its request settles it

    return await _finish_article(ctx, entry, fetched, canonical_identity, canonical), True


async def _submit_bili(ctx, url, parts, host, display, template=DEFAULT_TEMPLATE):
    """Create and fully process one entry for a Bilibili link, the article pipeline's twin.

    The identity is `bili:<BV号>:p<N>` (no part means part one), so `p=2` is another
    record and another note while a bare link and `p=1` are one. A short link has no BV
    to check, so its fast dedup runs on the normalized link and the resolved BV identity
    is re-checked once `bili_meta` has answered. A usable subtitle goes straight through
    the shared summarize-and-write path; without one, the optional local transcription is
    started (`bili_transcribe_start`) and the entry waits as `pending` with the job id -
    the service scheduler polls the job outside this request -
    and a transcription that cannot even start fails the entry with both reasons. The
    chosen note template rides the record like on the article side."""
    submitted = bili_identity(url)  # what the link itself says: the fast dedup
    existing = await _find(ctx.vault, submitted)
    if existing is not None:
        return existing, False

    meta, reason = await _bili_meta(ctx, url)
    if meta is None:
        # Nothing was learned about the source: file under the link's own identity, verbatim.
        return await _file_new_entry(
            ctx.vault, _record(submitted, url.strip(), display, "failed", error=reason, source="bili"),
            submitted)

    bvid = _meta_text(meta, "bvid")
    page = _url_page(parts, host) or 1
    pages = meta["pages"]
    if not 1 <= page <= len(pages):
        # meta answered, so the BV is authoritative even though the requested part is not;
        # the failed entry keeps the requested identity, so a resubmission locates it
        identity = f"bili:{bvid}:p{page}"
        return await _file_new_entry(
            ctx.vault,
            _record(identity, f"https://www.bilibili.com/video/{bvid}?p={page}",
                    _meta_text(meta, "title") or display, "failed", source="bili",
                    error=f"分 P 不存在：链接请求第 {page} 个分 P，该视频共有 {len(pages)} 个分 P"),
            identity)

    identity = f"bili:{bvid}:p{page}"  # meta's BV and the resolved part are the authority
    canonical = f"https://www.bilibili.com/video/{bvid}" + (f"?p={page}" if page > 1 else "")
    if identity != submitted:
        existing = await _find(ctx.vault, identity)
        if existing is not None:
            return existing, False  # the resolved source is already collected, in any lifecycle

    entry, created = await _file_new_entry(
        ctx.vault, _record(identity, canonical, _meta_text(meta, "title") or display, "processing",
                           source="bili", template=template), identity)
    if not created:
        return entry, False  # a concurrent submission claimed this source; its request settles it

    video_url = f"https://www.bilibili.com/video/{bvid}"  # the part rides the explicit `page`
    text, reason = await _bili_transcript(ctx, video_url, page)
    if text is None:
        job, start_reason = await _bili_transcribe_start(ctx, video_url, page)
        if job is None:
            return await _settle(ctx, entry, "failed",
                                 error=f"没有可用字幕：{reason}；{start_reason}"), True
        return await _settle(ctx, entry, "pending", transcribe_job=job,
                             error=f"本地转写已启动（任务 {job}），完成后自动生成摘要"), True

    return await _finish_video(ctx, entry, meta, text, identity, canonical), True


async def setup(ctx):
    async def recover_interrupted_transcriptions():
        # Setup follows Core's crash recovery and precedes Collect's own scheduler
        # and requests. No current attempt can own one of these saved claims.
        for entry in (await list_entries(ctx.vault))["entries"]:
            if entry["source"] == "bili" and entry["status"] == "processing":
                note_exists = await _summary_exists(ctx, entry)
                detail = (
                    f"已发现未关联的摘要笔记（{SUMMARY_DIR}）；已保留原文件，重试前请先检查并处理。"
                    if note_exists else
                    f"若中断前已写入摘要笔记，请先检查「{SUMMARY_DIR}」；已有摘要笔记不会被覆盖。"
                )
                interrupted = (
                    "服务重启，上次转写任务后的摘要处理已中断；可手动重试。"
                    if entry["transcribe_job"] else
                    "服务重启，视频采集处理在完成前中断；可手动重试。"
                )
                await _settle(ctx, entry, "failed", error=f"{interrupted}{detail}")

    await ctx.startup(recover_interrupted_transcriptions, summary="recover interrupted transcriptions")
    ctx.schedule("resume-transcriptions", "* * * * *", lambda: _resume_transcriptions(ctx), catch_up=True)

    async def json_object(request):
        try:
            data = await request.json()
        except ValueError:
            raise ValueError("request body must be JSON") from None
        if not isinstance(data, dict):
            raise ValueError("request body must be a JSON object")
        return data

    async def http_list(request):
        result = await list_entries(ctx.vault)
        return {"entries": [_public(entry) for entry in result["entries"]],
                "problems": result["problems"]}

    ctx.http("/entries", http_list)

    async def submit(url: str, title: str | None = None, template: str | None = None) -> dict:
        record, created = await submit_entry(ctx, url, title, template)
        return {"entry": _public(record), "created": created}

    async def http_create(request):
        data = await json_object(request)
        return await submit(data.get("url"), data.get("title"), data.get("template"))

    ctx.http("/entries", http_create, method="POST")
    ctx.tools("submit", submit, description=(
        "Save a web article or Bilibili video URL to the Collect list, not as a standalone summary. "
        "Optional title and Collect note template name; omit template to use the default. "
        "Returns entry (id, title, status, note_path, error, etc.) and created. The same source "
        "returns its existing entry with created=false without processing it again. Report success "
        "only if entry.status is success; report entry.error on failure. For pending/processing, "
        "use collect_status with entry.id to check later."), side_effect="vault_write")

    async def status(id: str) -> dict:
        entry_id = (id or "").strip()
        if not entry_id:
            raise ValueError("id must be a collect entry ID")
        entry = await _entry_by_id(ctx.vault, entry_id)
        if entry is None:
            raise ValueError(f"no collect entry with id {entry_id}")
        return {"entry": {key: entry[key] for key in STATUS_KEYS}}

    ctx.tools("status", status, description=(
        "Read one Collect entry by its id, including its current status and error. Read only; "
        "does not start or retry processing. Use after collect_submit returns pending or "
        "processing, or when the user asks about a known entry."), side_effect="read")

    async def http_templates(request):
        # The list presets the folder first: a fresh vault answers with the two defaults
        # it just wrote (one snapshot on that request), and every later read is pure.
        await ensure_templates(ctx.vault)
        return {"templates": await list_templates(ctx.vault)}

    ctx.http("/templates", http_templates)

    async def http_patch(request):
        data = await json_object(request)
        if data.get("action") == "retry":
            record = await retry_entry(ctx, data.get("id"))
            answer = {"entry": _public(record)}
            if record.get("_transcribing"):
                # the recorded job is still running: nothing was written, and the answer
                # says so next to the unchanged pending record
                answer["transcribing"] = True
            return answer
        if data.get("action") == "set_meta":
            # three-state per key, per the tasks `changes` convention: a value sets it,
            # null clears (category) or means no change (tags), an absent key is no change
            if "category" not in data and "tags" not in data:
                raise ValueError("set_meta takes category, tags, or both")
            changes = {}
            if "category" in data:
                changes["category"] = parse_category_ref(data["category"])
            if "tags" in data:
                parsed = parse_tags(data["tags"], "tags")
                if parsed is not None:
                    changes["tags"] = parsed
            record = await set_meta(ctx.vault, data.get("id"), changes)
            return {"entry": _public(record)}
        record = await set_lifecycle(ctx.vault, data.get("id"), data.get("action"))
        return {"entry": _public(record)}

    # PATCH matches the tasks convention for a partial modification of one record (id in
    # the body, a whitelisted change key): the plugin route layer matches literal paths,
    # so there is no /entries/{id} template to hang a POST action on either. The route
    # hosts the one-key moves - the lifecycle actions, the issue-04 retry (whose pipeline
    # runs inside this request's own operation) and the issue-06 metadata edit.
    ctx.http("/entries", http_patch, method="PATCH")

    async def http_transcribe_status(request):
        entry_id = (request.query_params.get("id") or "").strip()
        if not entry_id:
            raise ValueError("id must be a collect entry ID")
        entry = await _entry_by_id(ctx.vault, entry_id)
        if entry is None:
            raise ValueError(f"no collect entry with id {entry_id}")
        job = entry.get("transcribe_job")
        if entry["status"] != "pending" or not job:
            # only a pending wait carries a live job; anything else has no state to ask
            return {"id": entry_id, "job": None}
        report, reason = await _bili_transcribe_status(ctx, job)
        if report is None:
            # the tool's stable unknown-tool shape means the extension is off - there is
            # no live source to ask; any other failure is the tool's own error text, and
            # a status ask can only fail that way when the job is gone (the extension
            # restarted and lost its in-memory job), which the frontend reads as `lost`
            # rather than a 500
            if reason.startswith("视频采集扩展未启用"):
                return {"id": entry_id, "job": None}
            return {"id": entry_id, "job": {"state": "lost"}}
        answer = {"id": entry_id, "job": {"state": report["state"]}}
        if report["state"] == "running":
            # progress rides as-is (stage + fraction); the transcript never does: a done
            # answer carries the state alone and keeps the text in the processing pipeline
            progress = report.get("progress")
            answer["job"]["progress"] = progress if isinstance(progress, dict) else None
        elif report["state"] == "failed":
            failure = report.get("failure")
            if isinstance(failure, str) and failure.strip():
                answer["job"]["failure"] = failure
        return answer

    # GET /transcribe-status is the read-only side of the transcription wait (id as a
    # query parameter - the route layer matches literal paths, query strings never
    # participate): the Obsidian view polls it while a pending entry's recorded job
    # runs, so the wait shows its live stage and fraction. Pure read: it opens an
    # operation like every request, but writes nothing and commits nothing, and the
    # transcript body stays in the extension and the processing pipeline.
    ctx.http("/transcribe-status", http_transcribe_status)

    async def http_categories(request):
        return {"categories": await load_categories(ctx.vault)}

    ctx.http("/categories", http_categories)

    async def http_create_category(request):
        data = await json_object(request)
        return {"categories": await create_category(ctx.vault, data.get("name"))}

    ctx.http("/categories", http_create_category, method="POST")

    async def http_rename_category(request):
        data = await json_object(request)
        return {"categories": await rename_category(ctx.vault, data.get("from"), data.get("to"))}

    ctx.http("/categories", http_rename_category, method="PATCH")

    async def http_delete_category(request):
        data = await json_object(request)
        return {"categories": await delete_category(ctx.vault, data.get("name"))}

    ctx.http("/categories", http_delete_category, method="DELETE")
