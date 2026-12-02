"""Knowledge-gardener: turn a chosen batch of notes into mature notes, and report what it did.

Ticket 04 (`04-gardener-material-entry`) is the smallest closed loop: the workbench offers three
ways to name the material (a directory, a tag, a hand-picked list) plus an optional existing note
to merge into; the backend resolves that into one `synthesize` job through `ctx.jobs`; the job's
own model writes mature notes into the configured folder; and the finish callback turns the
Skill's trailing `gardener-report` fence into the record's structured `result`.

Three decisions worth naming, because they are the contract tickets 05 and 06 build on:

- **The whole task is one job, and the job is where notes are written.** Nothing here writes a
  note: the model does, inside the job's operation, so the run is one `ark(plugin:gardener)` commit
  that one `undo` reverts. The plugin's own HTTP routes only resolve material, submit, and read.
- **`delete` is excluded, and the report comes back as text.** The report is a fenced code block
  the Skill pins, parsed by the callback - never a tool. A job's model therefore cannot delete a
  note even if it wanted to (the engine refuses the call as well as hiding the schema), and the
  deletion suggestions ticket 05 acts on arrive as data the user must confirm, not as an action.
- **The folder and the sources are snapshotted into `input` at submit time.** The prompt the job's
  model reads is built from them, so changing the setting afterwards cannot re-target a run that
  already started, and the report can be checked against the exact material the job was given.

The report's shape is `{created: [...], modified: [...], deletions: [...]}`, each created/modified
row `{path, sources}` and each deletion row `{path, absorbed_by, reason}`. Missing or malformed is
not a failed job: `result` stays empty, and the page shows the model's raw answer and says the
report was unusable. Ticket 05 fills in the deletion semantics; this ticket only validates the
shape, and `deletions` is where it will land.

Ticket 06 adds the other job kind, `plan`, and one more thing worth naming:

- **A `plan` job cannot read a note body, and that is enforced by an allow-list.** Planning needs
  titles, directories, tags and heading outlines; it does not need text. `ctx.jobs.submit` takes an
  allow-list (`allow_tools`), so the model is offered those three tools and nothing else, and a call
  to any other name is refused. An allow-list rather than a denylist because a deny-list cannot
  anticipate a *group* that a keyword or a Skill mounts: a note titled `笔记/批注写法整理.md` once
  put 批注 in a plan prompt and mounted the annotations pair, whose `list` quotes note text back as
  原文 and whose `resolve` is a vault write. See the `PLAN_ALLOW_TOOLS` comment for what the list is
  and why the tests that pin the plan tool table are the real guard against a new Core tool.
- **`plan` returns clusters through its own fence, and the finish callback filters them.** The
  Skill pins a `gardener-plan` block holding `{clusters: [{name, description, notes}]}`; the
  callback parses it *and* drops any candidate the AI may not see, because the index already hides
  an `ai_exclude` directory or an `ark_ai: false` note and a plan is not allowed to put one back.
- **Confirming a cluster is one `synthesize` submission per cluster.** The confirm route snapshots
  the checked paths, the cluster name and the topic text into a job of its own, so two confirmed
  clusters are two independent runs rather than one merged one.
"""

import asyncio
import json
import logging
import re

import yaml

from ark_core import notes
from ark_core.config import ExcludeDirs

LOG = logging.getLogger("ark.plugins.gardener")

#: The one setting the ticket pins: where new mature notes go (the spec's `整理/` default).
#: Declared as `folder` because a setting key must match `[A-Za-z][A-Za-z0-9_-]*`.
DEFAULT_FOLDER = "整理/"
SETTINGS_NOTE = "settings.md"

#: The job kinds this plugin submits. `plan` (ticket 06) produces topic clusters from metadata
#: alone; `synthesize` (ticket 04) turns a confirmed batch of notes into mature ones. A plan is
#: never a write, and a confirm of a cluster is always a fresh `synthesize` - one per cluster.
SYNTHESIZE = "synthesize"
PLAN = "plan"

#: The three ways the workbench can name material. Each is a distinct input shape, so the job's
#: record (and the report's provenance) says which one the user chose. A confirmed cluster is not
#: one of them: it is the `paths` entry plus the cluster it came from, which is why the confirm
#: step reuses `POST /jobs` rather than inventing a fourth material route.
ENTRIES = ("folder", "tag", "paths")
ENTRY_LABELS = {"folder": "指定目录", "tag": "指定标签", "paths": "手动多选"}

#: The two scopes a `plan` job accepts: the whole vault, or one topic/task/question the user
#: typed. Both answer with clusters; the topic scope is the same job kind narrowed to what the
#: text points at, so the page has one confirmation UI rather than two.
PLAN_SCOPES = ("vault", "topic")

#: How many clusters one plan may return. A vault plan that answers with fifty clusters has not
#: planned anything a user can confirm, and the cap keeps a runaway answer from becoming fifty
#: buttons.
MAX_CLUSTERS = 12

#: How many candidate rows one plan's prompt carries, and therefore how many paths its answer may
#: name. A vault past this size is planned over its first rows in path order rather than over
#: everything: the alternative is a prompt whose material dwarfs its instruction, and the model
#: can still call `query_notes` itself to look at a directory the list did not reach.
MAX_PLAN_CANDIDATES = 300

#: What a `plan` job may be offered and what it must not - an **allow-list**, because "只读元数据"
#: is a statement about what the run *can* reach, and a deny-list cannot make it.
#:
#: The filter is the job's **tool table**, never a sentence in a prompt: the engine removes every
#: other schema before the model is offered anything, and a call by name is refused at dispatch
#: (`Agent._refused_message`). Bare names, which the engine matches against the published
#: `mcp__ark-core__<name>` too.
#:
#: Why an allow-list rather than the deny-list this file used to carry: the two Core tools below are
#: the precise reading of 只读元数据 this plugin needs. `query_notes` answers the index's own row
#: (path, title, folder, tags, degrees - no text), and `outline` answers the headings and the hash
#: (it opens the file, but the *answer* is the shape, which is the spec's 标题大纲). `ark_plan` is
#: the working-checklist tool and touches no vault data. Everything else - `read`/`search`/`recall`
#: (body text or a snippet of it), every write, every memory/checkpoint tool, and the two *mount*
#: tools (`ark_enable_toolset` / `ark_load_skill`) - is simply not on the list.
#:
#: A deny-list turned out to be the wrong shape, and the failure was live: `annotations` declares
#: `keywords: ("批注", "改稿", "revise")` and `on_demand: true`, and a plan's prompt carries the
#: *title* of every candidate note. A vault holding `笔记/批注写法整理.md` therefore put 批注 in
#: the prompt, the pre-mount signal mounted the group, and its `list` tool - which quotes note text
#: back as 原文 - was offered, plus `resolve`, a vault write. Neither was ever named by the list,
#: and neither is `external_write`, so `job_tool_policy` allowed them by default. An allow-list
#: cannot have that hole: a new Core tool, a new group, or a keyword that fires cannot widen a table
#: that only admits these three names.
#:
#: The pin against drift is `test_a_vault_plan_is_offered_metadata_tools_and_nothing_else` plus
#: `test_a_note_title_carrying_a_disclosure_keyword_does_not_widen_a_plan`: both assert the
#: *offered set* is exactly these tools, so a Core tool added later fails a test instead of silently
#: joining a plan's tool table.
PLAN_ALLOW_TOOLS = (
    "query_notes",  # the index row: path, title, folder, tags - no text
    "outline",      # the heading list and content hash - the answer is the shape
    "ark_plan",     # this turn's own working checklist: no vault data at all
)

#: Hard ceiling on one resolution, matching `query_notes`'s own `MAX_LIMIT`: a bulk job larger
#: than this is a planning problem, not a synthesize problem.
MAX_SOURCES = 500

#: The Skill that regulates the run, mounted by the `/gardener` line the prompt starts with. The
#: server reads it before the first model call, so the body is in the system area from step one.
SKILL = "gardener"

#: The fence the Skill pins. A trailing language tag, a body, and the closing fence; the *last*
#: fence wins, because a model that drafts twice ends by describing what it actually did.
REPORT_FENCE = re.compile(r"```gardener-report[ \t]*\r?\n(.*?)```", re.DOTALL)
REPORT_KEYS = ("created", "modified", "deletions")
NOTE_REF_KEYS = ("path", "sources")
DELETION_KEYS = ("path", "absorbed_by", "reason")

#: Where one 执行删除's outcome is recorded, plugin-relative under this plugin's data directory:
#: `deletions/<job id>.md`. A Markdown note rather than a hidden blob, because plugin data is
#: plain Markdown in the vault (`docs/plugins.md`) - greppable, attributed and undoable, and the
#: only durable store a plugin can write, since `ctx.jobs` is a read client plus submit/rerun and
#: never lets a plugin rewrite a job record.
EXECUTIONS = "deletions"

#: The exact sentence the spec pins for a report that could not be parsed. The workbench shows it
#: verbatim and offers no checkbox at all; the delete route refuses with the same text.
INVALID_REPORT = "报告格式无效，删除建议不可执行"

#: The two per-suggestion outcomes the report page shows after an execution. Fixed text, not an
#: enum with variants: the page renders these strings and nothing else, so the store and the view
#: cannot drift into "已删除？"/"skipped".
DELETED = "已删除"
KEPT = "未选"


def _folder_value(raw):
    """The configured folder as a directory prefix: trimmed, and with exactly one trailing `/`.

    A user who writes `整理` in the settings box means the directory `整理/`, and the prompt has to
    say the same thing the write path means - otherwise a `write` and a `patch` would disagree
    about where the mature notes live.
    """
    if not isinstance(raw, str):
        return DEFAULT_FOLDER
    value = raw.strip().replace("\\", "/").strip("/")
    return f"{value}/" if value else DEFAULT_FOLDER


async def _frontmatter(ctx):
    """This plugin's own settings note's frontmatter, or `{}` when there is no note yet."""
    try:
        text = await ctx.vault.read(SETTINGS_NOTE)
    except ValueError:
        return {}
    return _note_frontmatter(text)


def _note_frontmatter(text):
    """The frontmatter mapping of one note's text, or `{}` when it has none or it is not a mapping."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    end = next((index for index, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        return {}
    props = yaml.safe_load("\n".join(lines[1:end]))
    return props if isinstance(props, dict) else {}


async def folder_setting(ctx):
    """The configured mature-note folder, read from the note the host writes settings into.

    `ctx.settings` declares and serves the value but is not a getter, so the plugin reads its own
    note - the same Markdown the user can edit, which keeps hand edits authoritative.
    """
    return _folder_value((await _frontmatter(ctx)).get("folder"))


async def _call(ctx, name, arguments):
    """One Core tool's raw text answer; a refused call keeps the tool's own message."""
    try:
        return await ctx.call_tool(name, arguments)
    except ValueError as error:
        raise ValueError(f"{name} 失败：{error}") from error


async def _tool_json(ctx, name, arguments):
    """One single-document Core tool's JSON answer (`outline`, `read`, `write`)."""
    raw = await _call(ctx, name, arguments)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError(f"{name} 返回的不是 JSON") from None


def _rows(raw):
    """Every JSON document in one row-shaped tool's text, in order.

    `query_notes` (and `search`) answers one document per result, and the host's
    `ctx.call_tool` joins the parts with newlines - so the answer is a stream of JSON values,
    not a JSON array. Decoding them one after another is the only reading that keeps every
    row; `json.loads` refuses it, and reading a single document would silently drop the rest
    and report a folder of notes as one note.
    """
    decoder = json.JSONDecoder()
    rows, index, length = [], 0, len(raw)
    while index < length:
        while index < length and raw[index] in " \t\r\n":
            index += 1
        if index >= length:
            break
        try:
            row, index = decoder.raw_decode(raw, index)
        except json.JSONDecodeError:
            raise ValueError("工具返回的不是 JSON 行") from None
        rows.append(row)
    return rows


async def _query(ctx, **arguments):
    """`query_notes` as a row list, refused rather than guessed when a row is not a note."""
    rows = _rows(await _call(ctx, "query_notes", {"limit": MAX_SOURCES, **arguments}))
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str):
            raise ValueError("query_notes 返回的不是笔记行")
    return rows


async def _hash_of(ctx, path):
    """One note's content hash, through `outline` - which also proves the note exists."""
    data = await _tool_json(ctx, "outline", {"path": path})
    if not isinstance(data, dict) or not isinstance(data.get("content_hash"), str):
        raise ValueError(f"outline 没有返回 {path} 的内容哈希")
    return data["content_hash"]


def _text(value, what):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} 必须是非空文本")
    return value.strip()


def _paths(value):
    """A hand-picked material list: nonempty, deduplicated, order kept (it is the user's order)."""
    if not isinstance(value, list) or not value:
        raise ValueError("手动多选至少需要一个笔记路径")
    picked, seen = [], set()
    for item in value:
        path = _text(item, "笔记路径")
        if path not in seen:
            seen.add(path)
            picked.append(path)
    return picked


async def resolve_sources(ctx, data):
    """The material this submission names, as `[{path, content_hash}]` plus the entry it used.

    A directory and a tag come from the index, so their order is the index's; a hand-picked list
    keeps the user's own order. An empty resolution is refused here rather than submitted: a job
    that spends tokens learning that a folder is empty is a bug, not a feature.
    """
    entry = data.get("entry")
    if entry not in ENTRIES:
        raise ValueError(f"entry 必须是 {', '.join(ENTRIES)} 之一")
    if entry == "folder":
        folder = data.get("folder")
        if not isinstance(folder, str) or not folder.strip():
            raise ValueError("指定目录入口需要 folder（要整理哪个目录）")
        rows = await _query(ctx, folder=folder.strip())
        sources = [{"path": row["path"], "content_hash": row["content_hash"]} for row in rows]
        where = f"目录 {folder.strip()}"
    elif entry == "tag":
        tag = data.get("tag")
        if not isinstance(tag, str) or not tag.strip():
            raise ValueError("指定标签入口需要 tag（要整理哪个标签）")
        rows = await _query(ctx, tags_all=[tag.strip()])
        sources = [{"path": row["path"], "content_hash": row["content_hash"]} for row in rows]
        where = f"标签 {tag.strip()}"
    else:
        picked = _paths(data.get("paths"))
        sources = [{"path": path, "content_hash": await _hash_of(ctx, path)} for path in picked]
        where = "手动多选的笔记"
    if not sources:
        raise ValueError(f"{where} 下没有找到可整理的来源笔记，请换一个目录或标签")
    if len(sources) > MAX_SOURCES:
        raise ValueError(f"一次整理的来源不能超过 {MAX_SOURCES} 篇")
    return entry, sources, where


def build_prompt(*, folder, entry, sources, target, target_hash):
    """The instruction the job's model reads: the `/gardener` line, the material, and the rules.

    The leading `/gardener` is load-bearing rather than cosmetic: the server mounts that Skill's
    body into the system area before the first model call, so the writing rules and the report
    format are in front of the model even if it never chooses to load a Skill itself.
    """
    lines = [
        f"/{SKILL} 把下面这批来源笔记整理成成熟笔记。",
        "",
        f"成熟笔记文件夹：{folder}",
        f"本次材料入口：{ENTRY_LABELS[entry]}",
        "",
        f"来源笔记（共 {len(sources)} 篇，只读）：",
        *(f"- {source['path']}" for source in sources),
        "",
        "按园丁 Skill 的规则整理：形式由材料本身决定，不套固定模板；每篇成熟笔记末尾逐条列出上面"
        "这些来源；关键结论标注 [[笔记名#小标题]]（来源没有小标题时写 [[笔记名]]）；只写来源里真正"
        "有的东西，分歧照实说明，没有证据的地方不要编造。",
        "上面这些来源笔记只读：绝不 write、patch、set_props、move 或 delete 它们。",
        f"新建的成熟笔记写进 {folder}。",
        "最后附一个 gardener-report 围栏代码块，字段按 Skill 的约定。",
    ]
    if target:
        lines += [
            "",
            f"目标笔记（并入这篇已有笔记，不是新建）：{target}",
            f"目标笔记当前的内容哈希：{target_hash}",
            "并入要求：先读这篇笔记，用 patch 的 heading + content 或 find + replace 在合适位置"
            "加入新材料，并把上面的内容哈希作为 expected_hash 一起传；不要整篇覆盖，也不要另建"
            "文件。报告里把它写进 modified，不要写进 created。",
        ]
    return "\n".join(lines)


def _note_refs(value, what):
    """`[{path, sources}]` for one report array, refused unless every row is exactly that."""
    if not isinstance(value, list):
        raise ValueError(f"报告 {what} 必须是数组")
    rows = []
    for item in value:
        if not isinstance(item, dict) or set(item) != set(NOTE_REF_KEYS):
            raise ValueError(f"报告 {what} 的每一项恰好是 path 与 sources")
        path = _text(item["path"], f"报告 {what} 的 path")
        sources = item["sources"]
        if not isinstance(sources, list) or not sources:
            raise ValueError(f"报告 {what} 的 sources 必须是非空的笔记路径数组")
        rows.append({"path": path, "sources": [_text(source, "来源路径") for source in sources]})
    return rows


def _deletions(value):
    """`[{path, absorbed_by, reason, outcome}]` - the shape, with `outcome` empty until executed.

    Shape only: *which* suggestion may be deleted is decided against the vault afterwards
    (`deletable_paths`), because that needs reads. Keeping the two apart is what makes "the
    report was well formed" and "this note may be deleted" two different answers - the page shows
    a report it could parse, and a checkbox only for a note the vault agreed to lose.
    """
    if not isinstance(value, list):
        raise ValueError("报告 deletions 必须是数组")
    rows = []
    for item in value:
        if not isinstance(item, dict) or set(item) != set(DELETION_KEYS):
            raise ValueError("报告 deletions 的每一项恰好是 path、absorbed_by 与 reason")
        rows.append({
            "path": _text(item["path"], "删除建议的 path"),
            "absorbed_by": _text(item["absorbed_by"], "删除建议的 absorbed_by"),
            "reason": _text(item["reason"], "删除建议的 reason"),
            "outcome": None,
        })
    return rows


def parse_report(text):
    """The last ```gardener-report fence in `text`, validated - or None when it is unusable.

    None is the whole point: a model that forgets the fence, emits broken JSON, drops an array or
    types one wrong has not answered the contract, and inventing a report from prose would put
    deletion suggestions in front of the user that nobody can trace. The job still succeeds; the
    page shows the raw answer instead. Validation here is shape only, and it is the *last* fence
    because a drafting model's final block is the one that matches what it wrote.
    """
    if not isinstance(text, str):
        return None
    fences = REPORT_FENCE.findall(text)
    if not fences:
        return None
    try:
        data = json.loads(fences[-1])
        if not isinstance(data, dict) or set(data) != set(REPORT_KEYS):
            return None
        return {
            "created": _note_refs(data["created"], "created"),
            "modified": _note_refs(data["modified"], "modified"),
            "deletions": _deletions(data["deletions"]),
        }
    except (ValueError, json.JSONDecodeError):
        return None


async def _may_delete(ctx, path):
    """Whether the vault would let this suggestion happen - the spec's three refusals, quietly.

    Reuses Core's own rules instead of restating them: `ExcludeDirs` is the normalisation
    `resolve_for_write` compares read-only prefixes with, `ctx.ai_exclude` is the index's own
    exclusion list, and `notes.is_ai_excluded` is the `ark_ai: false` reading. `read` answers both
    "does this note exist" and "what does its frontmatter say" in one call, and it is the one Core
    read that opens a note by path - which is exactly the question here, not a discovery.
    """
    if not isinstance(path, str) or not path.endswith(".md"):
        return False
    # `[core] readonly` is stored verbatim (`raw/`), `ai_exclude` already normalised (`raw`), and
    # `ExcludeDirs.matches` compares stripped prefixes - so the readonly list is stripped here.
    if ExcludeDirs(tuple(entry.strip().strip("/\\") for entry in ctx.readonly)).matches(path):
        return False  # under a `[core] readonly` prefix: never a deletion candidate
    if ctx.ai_exclude.matches(path):
        return False  # an `[core] ai_exclude` prefix: the AI never saw it, so it cannot have judged it
    try:
        text = await ctx.call_tool("read", {"path": path})
    except ValueError:
        return False  # missing, or not a readable note: there is nothing to delete, so no suggestion
    return not notes.is_ai_excluded(notes.parse(text)[0])


#: Memo of already-filtered reports, keyed by `(job id, the exact answer text it came from)`.
#:
#: `job_view` re-derives a report from `result_text` whenever the finish callback has not stored
#: `result` (a poll can land between the engine's terminal write and its callback). That derivation
#: is pure - same answer text in, same filtered report out until the vault changes - but it costs
#: one Core `read` per deletion suggestion. `GET /jobs` renders **every** job and the workbench
#: polls it, so without this an unfilled terminal job re-reads its candidates on every poll for as
#: long as the plugin runs: O(jobs x candidates) reads per poll.
#:
#: Keying on the answer text is what makes the memo safe rather than a cache to invalidate: a
#: changed answer is a different key and recomputes, and the deleted/read-only checks that could
#: change between polls are re-applied by `filter_report` on the *stored* path (the callback), which
#: is the one the page reads once it has run. The window this covers is the pre-callback one, where
#: the answer text is fixed and the vault is not being written by this job.
#:
#: Bounded so a long-lived process cannot accumulate entries; 256 is far above any plausible number
#: of jobs whose callback never ran (the same job would have to change its answer text 256 times).
_FILTERED = {}
_FILTERED_MAX = 256


def _memo_key(record):
    """The identity of one *derivation*: this job, this answer text. A new text is a new entry."""
    return (str(record.get("id")), record.get("result_text") or "")


def _memo_get(key):
    return _FILTERED.get(key)


def _memo_put(key, report):
    if len(_FILTERED) >= _FILTERED_MAX:
        # Oldest first: a dict keeps insertion order, and the oldest entry is the least likely to
        # be polled again (its job has been terminal the longest).
        for stale in list(_FILTERED)[: max(1, _FILTERED_MAX // 4)]:
            _FILTERED.pop(stale, None)
    _FILTERED[key] = report
    return report


async def filter_report(ctx, report):
    """`report` with every undeletable suggestion silently dropped; None stays None.

    Silent on purpose, as the spec words it: a suggestion the vault refuses is not an error the
    user must resolve, it is a row that must never appear. Keeping the report otherwise intact is
    what lets the page still show what the run created and modified.
    """
    if report is None:
        return None
    kept = [row for row in report["deletions"] if await _may_delete(ctx, row["path"])]
    return {**report, "deletions": kept}


def _now(ctx):
    """The host clock, as the execution record's timestamp."""
    return ctx.clock().isoformat(timespec="seconds")


def _execution_path(job_id):
    return f"{EXECUTIONS}/{job_id}.md"


def _execution_note(job_id, executed_at, results, summary):
    """The durable record of one 执行删除, as a Markdown note in this plugin's data directory."""
    props = yaml.safe_dump(
        {"job": job_id, "executed_at": executed_at, "results": results},
        sort_keys=False, allow_unicode=True,
    )
    return f"---\n{props}---\n\n{summary}\n"


async def execution_of(ctx, job_id):
    """One job's recorded 执行删除, or None when it has never been executed.

    This is the idempotency seam, and it is a note rather than a record field because `ctx.jobs`
    is a read client plus submit/rerun: a plugin cannot rewrite a job record, and re-submitting
    would spend a model call to remember something the plugin already knows.
    """
    try:
        text = await ctx.vault.read(_execution_path(job_id))
    except ValueError:
        return None
    props = _note_frontmatter(text)
    results = props.get("results")
    if not isinstance(results, list):
        return None
    rows = []
    for item in results:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            return None
        outcome = item.get("outcome")
        rows.append({"path": item["path"], "outcome": outcome if outcome in (DELETED, KEPT) else KEPT})
    return {
        "executed_at": props.get("executed_at") if isinstance(props.get("executed_at"), str) else None,
        "results": rows,
        "summary": text.split("---", 2)[-1].strip(),
    }


def _with_outcomes(report, execution):
    """`report` with each suggestion carrying the outcome the execution recorded for it."""
    outcomes = {row["path"]: row["outcome"] for row in execution["results"]}
    return {
        **report,
        "deletions": [
            {**row, "outcome": outcomes.get(row["path"], KEPT)} for row in report["deletions"]
        ],
    }


#: The fence the plan Skill pins, its one key, and the three fields every cluster carries. The
#: schema tickets 08's evals grade: `{"clusters": [{"name", "description", "notes": [path]}]}`.
PLAN_FENCE = re.compile(r"```gardener-plan[ \t]*\r?\n(.*?)```", re.DOTALL)
PLAN_KEYS = ("clusters",)
CLUSTER_KEYS = ("name", "description", "notes")

#: The Skill a `plan` job mounts, through the `/gardener-plan` line its prompt starts with. A
#: second Skill rather than a section of `gardener` because the two jobs have opposite read
#: policies: `synthesize` must read its sources, `plan` must not read any body. One body stating
#: both would leave the model to decide which applies, and the metadata-only rule has to be
#: unambiguous. See the plan prompt's own comment for why the mount is a slash line.
PLAN_SKILL = "gardener-plan"


async def visible_candidates(ctx):
    """Every note the AI may see, as `{path, title, folder, tags}`, in path order.

    `query_notes` is the only reader here, so this is the index's own answer: an `[core]
    ai_exclude` directory never enters the index, and a note whose frontmatter says `ark_ai:
    false` is dropped by the same sync. The plugin therefore makes no visibility decision of its
    own - it asks the one authority, which is also why a plan cannot see a note the AI may not.
    """
    rows = await _query(ctx, sort_by="path")
    return [
        {
            "path": row["path"],
            "title": row.get("title") or "",
            "folder": row.get("folder") or "",
            "tags": row.get("tags") if isinstance(row.get("tags"), list) else [],
        }
        for row in rows
    ]


def _candidate_line(candidate):
    """One candidate as the prompt reads it: path, title, directory and tags - no body."""
    tags = " ".join(f"#{tag}" for tag in candidate["tags"])
    directory = candidate["folder"] or "（根目录）"
    parts = [candidate["path"], candidate["title"] or "（无标题）", directory]
    if tags:
        parts.append(tags)
    return "- " + " | ".join(parts)


def build_plan_prompt(*, scope, text, candidates):
    """The instruction a `plan` job's model reads: the `/gardener-plan` line, the metadata, rules.

    Two things are load-bearing rather than cosmetic. The leading `/gardener-plan` mounts that
    Skill's body into the system area before the first model call, so the metadata-only rule is in
    front of the model even if it never chooses to load a Skill itself. And the candidate list is
    *metadata the plugin already read*, not a hint about what to fetch: pass the rows the index
    answered, so the model plans over titles, directories and tags instead of spending its steps
    re-reading the vault. `outline` is offered for the one thing the row does not carry (a note's
    headings), and nothing that answers with body text is offered at all - `PLAN_ALLOW_TOOLS`
    is what removes those schemas, and the Skill says so once for the model's benefit.
    """
    lines = [f"/{PLAN_SKILL} 只读元数据，规划出可以各自整理成一篇成熟笔记的主题簇。", ""]
    if scope == "topic":
        lines += [f"用户要做的主题 / 任务 / 问题：{text}", ""]
    else:
        lines += ["规划范围：全库", ""]
    lines += [f"候选笔记（共 {len(candidates)} 篇，每行是 路径 | 标题 | 目录 | 标签）："]
    lines += [_candidate_line(candidate) for candidate in candidates]
    lines += [
        "",
        "在这个范围里找出主题簇，每簇恰好三个字段：name（能自己说清内容的短标题）、"
        "description（一句话说明这簇笔记合起来在讲什么）、notes（候选笔记的路径数组）。",
        "- notes 只能从上面这份候选清单里挑，路径原样照抄；清单之外的路径一律无效。",
        "- 不要为了凑数把无关的笔记塞进同一簇；一组里只有一篇也能整理时才给单篇簇。",
        f"- 最多 {MAX_CLUSTERS} 簇，宁可少而准。",
    ]
    if scope == "topic":
        lines += [
            "- 本次只产出 1 个簇（clusters 数组恰好一个元素）；候选里确实没有相关的笔记时，"
            "也给出这一个簇，在 description 里说明资料不足，notes 放最接近的几篇，不要编造路径。",
        ]
    lines += [
        "",
        "只用只读元数据的工具：query_notes 按目录、标签或属性筛选候选，outline 看某篇笔记的"
        "标题大纲。不要读笔记正文 —— 本次作业没有提供读取正文的工具，规划也不需要它。",
        "最后附一个 gardener-plan 围栏代码块，内容是 {\"clusters\": [...]}，字段按 Skill 的约定。",
    ]
    return "\n".join(lines)


def build_confirm_prompt(*, folder, cluster, topic, sources):
    """The `synthesize` instruction a confirmed cluster becomes: the topic, then the usual rules.

    Built *from* `build_prompt` rather than beside it, so a change to the writing rules reaches
    both paths. The topic lines go right after the `/gardener` line, because the slash mount only
    reads the first line and a model reading "整理这批来源" then "用户最初的问题是…" in that order
    gets the frame before the material.
    """
    body = build_prompt(
        folder=folder, entry="paths", sources=sources, target=None, target_hash=None
    )
    context = [
        line
        for line in (
            f"本次确认的主题簇：{cluster}" if cluster else "",
            f"用户最初的主题 / 任务 / 问题：{topic}" if topic else "",
        )
        if line
    ]
    if not context:
        return body
    head, _, rest = body.partition("\n")
    return head + "\n" + "\n".join(context) + "\n" + rest


def _cluster(value):
    """One cluster, refused unless it is exactly a name, a one-line description and note paths."""
    if not isinstance(value, dict) or set(value) != set(CLUSTER_KEYS):
        raise ValueError("主题簇的每一项恰好是 name、description 与 notes")
    name = _text(value["name"], "主题簇的 name")
    description = _text(value["description"], "主题簇的 description")
    notes = value["notes"]
    if not isinstance(notes, list) or not notes:
        raise ValueError(f"主题簇「{name}」的 notes 必须是非空的笔记路径数组")
    return {"name": name, "description": description,
            "notes": [_text(note, "候选笔记路径") for note in notes]}


def parse_plan(text, allowed=None, limit=MAX_CLUSTERS):
    """The last ```gardener-plan fence in `text`, validated and filtered - or None.

    `allowed` is the set of vault paths the plan may name: the notes the submitter's index
    answered with when the job was queued, i.e. exactly what the AI is allowed to see. Every
    candidate is intersected with it here, which is the spec's "解析时再过滤一次": the index
    already hides an `[core] ai_exclude` directory and an `ark_ai: false` note from the model, and
    a plan must not be able to reintroduce one by writing its path into the answer. A path outside
    the set is dropped, not refused - a model naming one note it should not have seen should not
    cost the user the other clusters.

    `limit` is 1 for the topic scope and `MAX_CLUSTERS` for the vault scope: a topic plan is a
    candidate search for **one** cluster (the spec's "产出一个簇"), so a model that answers three
    has not done what it was asked even though each cluster is individually well-formed. Cutting
    to the first keeps the promise the page makes - one cluster per topic plan - without inventing
    an answer; the rest stays readable in the job's raw text.

    None means "unusable", exactly as `parse_report` means it: no fence, broken JSON, a missing
    key, a cluster that is not three fields, or nothing left after filtering. The job still
    succeeds, and the page shows the raw answer with no confirm button at all.
    """
    if not isinstance(text, str):
        return None
    fences = PLAN_FENCE.findall(text)
    if not fences:
        return None
    try:
        data = json.loads(fences[-1])
        if not isinstance(data, dict) or set(data) != set(PLAN_KEYS):
            return None
        if not isinstance(data["clusters"], list) or not data["clusters"]:
            return None
        clusters = []
        for item in data["clusters"]:
            cluster = _cluster(item)
            kept = [path for path in dict.fromkeys(cluster["notes"])
                    if allowed is None or path in allowed]
            if not kept:
                continue  # nothing the AI may see: an unconfirmable cluster is not a cluster
            clusters.append({**cluster, "notes": kept})
        if not clusters:
            return None
        return {"clusters": clusters[:limit]}
    except (ValueError, json.JSONDecodeError):
        return None


def plan_limit(record):
    """How many clusters this record's scope may show: one for a topic, the cap for a vault."""
    kind_input = record.get("input") if isinstance(record.get("input"), dict) else {}
    return 1 if kind_input.get("scope") == "topic" else MAX_CLUSTERS


def parse_terminal(record):
    """The structured result for any finished job this plugin submits: a plan or a report.

    One handler, two shapes, because `ctx.jobs.on_finish` registers exactly one callback per
    plugin. A `plan` job answers with clusters and a `synthesize` job with a report; anything else
    (an unknown kind a future ticket adds) leaves `result` empty rather than guessing.
    """
    text = record.get("result_text")
    if record.get("kind") == PLAN:
        kind_input = record.get("input") if isinstance(record.get("input"), dict) else {}
        queued = kind_input.get("candidates")
        return parse_plan(
            text,
            set(queued) if isinstance(queued, list) else None,
            plan_limit(record),
        )
    if record.get("kind") == SYNTHESIZE:
        return parse_report(text)
    return None


def plan_facts(record):
    """A `plan` job's own fields, merged into every job view; empty for a `synthesize` job.

    Kept out of `job_view`'s report branch on purpose: a plan has no report, and the page decides
    what to render from `kind` before it looks at either. `clusters` is read from `result` when the
    finish callback filled it, and parsed from `result_text` otherwise - the same two-path rule
    `job_view` applies to reports, for the same reason (a poll can land between the terminal write
    and the callback). Both paths pass the same candidate set the job was queued with, so the page
    and the record cannot disagree about which notes exist.
    """
    if record.get("kind") != PLAN:
        return {}
    kind_input = record.get("input") if isinstance(record.get("input"), dict) else {}
    queued = kind_input.get("candidates")
    allowed = set(queued) if isinstance(queued, list) else None
    stored = record.get("result")
    plan = stored if isinstance(stored, dict) else parse_plan(
        record.get("result_text"), allowed, plan_limit(record)
    )
    return {
        "scope": kind_input.get("scope"),
        "text": kind_input.get("text"),
        "clusters": plan["clusters"] if plan else [],
        "plan_is_valid": plan is not None,
        "candidate_count": len(allowed) if allowed is not None else 0,
        "cluster_count": len(plan["clusters"]) if plan else 0,
    }


async def job_view(ctx, record):
    """One job as the workbench reads it: the record's facts, its report, and any execution.

    The report is taken from `result` when the finish callback has already filled it, and parsed
    from `result_text` when it has not. Both paths run the same pure function on the same text, so
    the answer cannot depend on which of the two writes a poll happened to land between - the
    engine writes the terminal record *before* the callback runs, and a page that raced that
    window would otherwise show "报告格式无效" for a perfectly good report.

    A `plan` job has no report: its `result` is a cluster list, so it renders through `plan_facts`
    and `report` stays null rather than handing the page a dict it cannot read.

    `result` is already filtered (the callback dropped the suggestions the vault refuses); the
    parse fallback filters the same way here, so the window shows fewer rows rather than more -
    and never a row the vault would refuse to delete.

    The fallback is memoized by `(job id, result_text)` (see `_FILTERED`), because this view is
    rendered for *every* job on every `GET /jobs` poll and the fallback costs a Core `read` per
    deletion suggestion. Without it a vault with many gardener jobs pays O(jobs x candidates)
    reads per poll, forever, for jobs that will never change again. The memo cannot show a stale
    answer: it is keyed on the exact text it derived from, and the checks that could change
    (read-only prefixes, `ai_exclude`, the note existing) are re-applied on the stored path by the
    callback that fills `result` - which is the path every later poll takes.
    """
    plan = plan_facts(record)
    if plan:
        report = None
        execution = None
    else:
        stored = record.get("result")
        if isinstance(stored, dict):
            report = stored
        else:
            key = _memo_key(record)
            report = _memo_get(key)
            if report is None:
                parsed = parse_report(record.get("result_text"))
                # `None` is memoized too: "this text has no usable report" is the expensive case
                # that repeats hardest (a failed parse still walks every fence).
                report = _memo_put(key, await filter_report(ctx, parsed))
        execution = await execution_of(ctx, str(record.get("id")))
        if report is not None and execution is not None:
            report = _with_outcomes(report, execution)
    kind_input = record.get("input") if isinstance(record.get("input"), dict) else {}
    sources = kind_input.get("sources")
    return {
        "id": record.get("id"),
        "kind": record.get("kind"),
        "status": record.get("status"),
        "entry": kind_input.get("entry"),
        "folder": kind_input.get("folder"),
        "material": kind_input.get("material"),
        "target": kind_input.get("target"),
        "sources": sources if isinstance(sources, list) else [],
        "source_count": len(sources) if isinstance(sources, list) else 0,
        "report": report,
        "report_is_valid": report is not None,
        "execution": execution,
        **plan,
        "result_text": record.get("result_text") or "",
        "error": record.get("error"),
        "commit": record.get("commit"),
        "usage": record.get("usage"),
        "created_at": record.get("created_at"),
        "started_at": record.get("started_at"),
        "ended_at": record.get("ended_at"),
    }


#: The terminal states that are news to the user. A notice is produced per *record*, and the
#: record has exactly one terminal state, so this tuple is also the guarantee that a state is
#: announced once: `interrupted` is here on purpose - a run a restart killed is the one outcome
#: nobody is watching the page for.
NOTIFIED_STATES = ("succeeded", "failed", "interrupted")

#: The location a notice opens. `ctx.notify`'s record shape says "the openable location", and a
#: receiver that only knows vault notes opens this as one - so the scheme is the receiver's
#: contract: the Obsidian shell routes `ark://plugin/<name>/<view>?job=<id>` to that plugin view
#: instead of calling `workspace.openLinkText`. It is a URL rather than a note path because the
#: ticket asks for the page positioned at the report, and no note *is* that page.
PAGE_ROUTE = "ark://plugin/gardener/workbench"


def notice_path(job_id):
    """The notice's `path`: the gardener page, positioned at that job's report."""
    return f"{PAGE_ROUTE}?job={job_id}"


def notice_id(record):
    """The notice's stable identity: the job id plus its terminal state.

    This is what "each terminal state notifies exactly once" is built on - the channel retires a
    *confirmed* id forever (`ark_agent.plugins.merge_notifications`), so the identity alone gives
    the once-per-state guarantee and no second dedup store is needed here.
    """
    return f"{record.get('id')}:{record.get('status')}"


def job_material_label(record):
    """Which material the run was given, in the words the page's job rows use."""
    kind_input = record.get("input") if isinstance(record.get("input"), dict) else {}
    entry = kind_input.get("entry")
    material = kind_input.get("material")
    if entry == "folder":
        return f"目录 {material or '—'}"
    if entry == "tag":
        return f"标签 {material or '—'}"
    if entry == "paths":
        sources = kind_input.get("sources")
        return f"手动多选 {len(sources) if isinstance(sources, list) else 0} 篇"
    return "整理"


def _outcome_text(record):
    """`，新建 2 篇，修改 1 篇` for a parsed report, or "" when there is none to count.

    The report is read the same way `job_view` reads it - the stored `result` when the finish
    callback has filled it, else parsed from `result_text` - so the notice's wording never
    depends on whether a delivery round happened to land before or after that callback (which
    is a real ordering: the startup round runs while the engine is still replaying the
    callbacks a dead process owed). Pure either way, so it cannot disagree with the page.
    """
    stored = record.get("result")
    report = stored if isinstance(stored, dict) else parse_report(record.get("result_text"))
    if not isinstance(report, dict):
        return ""
    counts = []
    for key, verb in (("created", "新建"), ("modified", "修改")):
        rows = report.get(key)
        if isinstance(rows, list) and rows:
            counts.append(f"{verb} {len(rows)} 篇")
    return "，" + "，".join(counts) if counts else ""


def notice_body(record):
    """The notice's display text: which run it was, and how it ended.

    The ending is the record's own `error` verbatim - the same sentence the page shows - so a
    budget-exhausted failure reads as 预算用尽 in the notice without this function knowing what
    a budget is (`jobs.BUDGET_EXHAUSTED` already wrote the user-facing wording).
    """
    kind = "规划" if record.get("kind") == "plan" else "整理"
    status = record.get("status")
    subject = f"作业 {str(record.get('id'))[:8]}（{job_material_label(record)}）"
    if status == "succeeded":
        return f"{kind}完成：{subject}{_outcome_text(record)}"
    if status == "failed":
        return f"{kind}失败：{subject}：{record.get('error') or '没有原因记录'}"
    return f"{kind}中断：{subject}：{record.get('error') or '没有原因记录'}"


def current_notices(ctx):
    """The producer callback for `ctx.notify`: every terminal run this plugin ended, right now.

    Recomputed from the job records at every delivery round and every fetch, exactly like the
    tasks plugin's reminders: the record is the authority, so a job that ends (or one a restart
    turned `interrupted`) becomes pending on the next round with no bookkeeping of ours. The
    records are only ever *asserted*; `ctx.notify` owns the pending/confirmed state and therefore
    the once-per-identity delivery.
    """
    async def current():
        return [
            {"id": notice_id(record), "body": notice_body(record), "path": notice_path(record["id"])}
            for record in ctx.jobs.list()
            if record.get("status") in NOTIFIED_STATES
        ]

    return current


#: One lock per job id, for the length of one 执行删除. The idempotency key is the deletions note,
#: and it can only be written *after* the `delete` call (the note is part of the same snapshot, so
#: writing it first would record an execution that a refused delete never performed). That leaves a
#: window two simultaneous requests could both pass: both read "no note yet", both call `delete`,
#: and the vault ends up with two snapshots - the second one deleting notes whose recorded outcome
#: the first one already wrote as `未选`. The Core operation guard does not close it, because it
#: only refuses a *shared* file: two disjoint ticks write different notes. This lock does, by making
#: read-note → delete → write-note atomic within the process. Keyed by job id so that executions of
#: different jobs never wait on each other. Single-process only by construction: a plugin backend
#: lives in the Ark service process, so there is no second process to race (unlike the job engine's
#: cross-restart concerns).
_DELETE_LOCKS: dict[str, asyncio.Lock] = {}


def _delete_lock(job_id):
    """The lock for one job id, created on first use and kept (ids are one-per-job, so this is bounded)."""
    lock = _DELETE_LOCKS.get(job_id)
    if lock is None:
        lock = _DELETE_LOCKS.setdefault(job_id, asyncio.Lock())
    return lock


async def execute_delete(ctx, job_id, selected):
    """Delete the ticked suggestions of one job, as one snapshot, and record what happened.

    Five properties, each of which is the ticket's wording:

    - **Only ticks delete.** `selected` names what the user checked; a suggestion whose path is
      absent from it is recorded as `未选` and never reaches the tool.
    - **One call, one snapshot.** Every deletion and every re-pointed inbound link goes through a
      single `delete` call, so `undo` (one `git revert`) restores all of it. The `replacement` for
      each path is its own `absorbed_by`, which is how a deleted note's inbound links land on the
      mature note that absorbed it instead of dangling.
    - **A second click deletes nothing.** The execution is recorded before the answer returns, and
      a job that already has a record is answered from it - so the second click is a read.
    - **Simultaneous clicks behave like the second one.** The read-check-delete-write sequence runs
      under a per-job lock, so a request that arrives while another is mid-execution waits and then
      reads the completed record instead of racing it (`_DELETE_LOCKS`).
    - **Only suggestions the report actually holds, and the vault still allows.** The selection is
      intersected with the stored report, so a request naming an arbitrary path cannot turn this
      route into an unrestricted delete - and `report_is_valid` is required, because an unusable
      report means there is nothing to tick (the refusal says the spec's sentence).
    """
    async with _delete_lock(job_id):
        return await _execute_delete_locked(ctx, job_id, selected)


async def _execute_delete_locked(ctx, job_id, selected):
    """`execute_delete`'s body; only ever entered holding that job's lock."""
    record = ctx.jobs.get(job_id)
    if record.get("status") != "succeeded":
        raise ValueError(f"作业 {job_id} 还没有成功结束，没有可执行的删除建议")
    stored = record.get("result")
    if not isinstance(stored, dict):
        raise ValueError(INVALID_REPORT)
    report = stored
    previous = await execution_of(ctx, job_id)
    if previous is not None:
        return {"job": job_id, "executed": False, "execution": previous,
                "report": _with_outcomes(report, previous)}

    suggestions = {row["path"]: row for row in report.get("deletions") or []}
    if not isinstance(selected, list):
        raise ValueError("selected 必须是删除建议路径的数组")
    ticked, seen = [], set()
    for item in selected:
        path = _text(item, "删除建议路径")
        if path in seen:
            continue
        seen.add(path)
        if path not in suggestions:
            raise ValueError(f"{path} 不是这个作业的删除建议，不能执行")
        ticked.append(path)

    executed_at = _now(ctx)
    results = [{"path": path, "outcome": DELETED} for path in ticked]
    results += [
        {"path": path, "outcome": KEPT} for path in suggestions if path not in seen
    ]
    if ticked:
        # One call: the tool commits the deletions and the link rewrites together, so one `undo`
        # puts every note and every re-pointed link back. `absorbed_by` is the suggestion's own
        # mature note, so a link to a deleted fragment keeps working by pointing at what absorbed it.
        summary = await ctx.call_tool("delete", {"paths": [
            {"path": path, "replacement": suggestions[path]["absorbed_by"]} for path in ticked
        ]})
    else:
        summary = "没有勾选任何删除建议，未执行删除"
    note = _execution_note(job_id, executed_at, results, summary)
    await ctx.vault.write(_execution_path(job_id), note, mode="overwrite")
    execution = await execution_of(ctx, job_id)
    return {
        "job": job_id,
        "executed": bool(ticked),
        "commit": (ctx.jobs.get(job_id) or {}).get("commit"),
        "execution": execution,
        "report": _with_outcomes(report, execution),
    }


async def setup(ctx):
    """Register the setting, the job routes, the finish callback's report parse, 执行删除, the notices."""

    ctx.settings({
        "folder": {
            "type": "string",
            "default": DEFAULT_FOLDER,
            "description": "新建成熟笔记写入的文件夹（vault 相对路径）",
        },
    })

    async def on_finish(record):
        """Fill the record's structured `result` from whichever fence this job kind pins.

        A `plan` job answers with clusters and a `synthesize` job with a report, so the dispatch
        is by kind (`parse_terminal`). The report path keeps ticket 05's rule: the vault's own
        refusals are applied here, at the one moment the result becomes durable, so the stored
        `result` is already the list the page may show a checkbox for. That filter reads notes,
        and a Core read needs an operation to belong to, so it runs inside `ctx.startup` - one
        plugin operation around a read-only callback, which commits nothing.
        """
        if record.get("kind") == PLAN:
            return parse_terminal(record)
        report = parse_report(record.get("result_text"))
        if report is None:
            return None
        return await ctx.startup(
            lambda: filter_report(ctx, report), summary="gardener 删除建议校验"
        )

    # The *durable* registration, not a submit-time argument: a submit-time callback lives only
    # in the process that submitted the job, so an `interrupted` run (the service restarted
    # while it was working) would never have its report parsed. Registered here, the engine
    # replays every terminal job this plugin is still owed on the next start (ADR 0007), and
    # delivers each of this process's own runs too.
    ctx.jobs.on_finish(on_finish)

    async def json_object(request):
        try:
            data = await request.json()
        except ValueError:
            raise ValueError("请求体必须是 JSON") from None
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    async def submit(request):
        """Resolve the material, snapshot it into the job's input, and queue one `synthesize`."""
        data = await json_object(request)
        folder = await folder_setting(ctx)
        entry, sources, where = await resolve_sources(ctx, data)
        target, target_hash = None, None
        if data.get("target") is not None:
            target = _text(data.get("target"), "target")
            target_hash = await _hash_of(ctx, target)
        material = data.get("folder") if entry == "folder" else data.get("tag") if entry == "tag" else None
        payload = {
            "prompt": build_prompt(
                folder=folder,
                entry=entry,
                sources=sources,
                target=target,
                target_hash=target_hash,
            ),
            "entry": entry,
            "folder": folder,
            "material": material,
            "target": target,
            "sources": sources,
        }
        job_id = ctx.jobs.submit(
            SYNTHESIZE,
            payload,
            exclude_tools=("delete",),
        )
        return {"id": job_id, "entry": entry, "folder": folder, "source_count": len(sources),
                "sources": sources, "target": target}

    ctx.http("/jobs", submit, method="POST")

    async def list_jobs(request):
        """This plugin's jobs, newest first, each rendered with its report and the folder it used."""
        return {
            "folder": await folder_setting(ctx),
            "jobs": [await job_view(ctx, record) for record in ctx.jobs.list()],
        }

    ctx.http("/jobs", list_jobs)

    async def one_job(request):
        """One job by id. A query parameter, not `/jobs/<id>`: plugin routes match literally."""
        job_id = request.query_params.get("id")
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("需要一个作业 id")
        return {"job": await job_view(ctx, ctx.jobs.get(job_id.strip()))}

    ctx.http("/job", one_job)

    async def list_notes(request):
        """The vault's notes as `{path, title}`, for the manual multi-select.

        Read-only and index-driven, so a note the AI may not see (an `ai_exclude` directory or
        `ark_ai: false`) never appears as a candidate - the same invisibility the job inherits.
        """
        rows = await _query(ctx, sort_by="path")
        return {"notes": [{"path": row["path"], "title": row["title"]} for row in rows]}

    ctx.http("/notes", list_notes)

    # ------------------------------------------------- ticket 05: 删除建议与勾选执行
    async def execute(request):
        """`POST /delete {job, selected: [path, ...]}`: delete the ticked suggestions, once.

        A body rather than a query parameter even though the job id alone would fit one: the
        selection is a list, and a URL that carries it would be a URL whose length depends on how
        many notes the model suggested. The route matches literally, so the id travels in the body.
        """
        data = await json_object(request)
        job_id = _text(data.get("job"), "作业 id")
        return await execute_delete(ctx, job_id, data.get("selected"))

    ctx.http("/delete", execute, method="POST")

    # --------------------------------------------------------------------- notifications (07) --
    # The channel is producer-driven: `ctx.notify(current)` runs one delivery round, and the
    # producing plugin is the one that calls it. Arming it here also registers the receiving
    # protocol (GET/POST /v1/plugins/gardener/notifications) the Obsidian shell polls, so the
    # first round at startup is both "announce whatever a dead process owed" and "open the
    # channel" - `ctx.startup` is not needed for that: the round itself is the plugin operation.
    current = current_notices(ctx)
    try:
        await ctx.notify(current)
    except Exception as error:
        # A refused write must not disable the plugin: the scans below keep trying, and the
        # receiving routes are registered before the round writes anything.
        LOG.warning("gardener start notification round failed: %s", error)

    async def scan_notices():
        """One delivery round, on the minute.

        A cron rather than a hook on each plugin request: a job finishes minutes after the
        request that submitted it, with nobody looking at the page - and the shell polls the
        channel every 15 s, so a round that only ran while the page was open would leave the
        notice undelivered exactly when it matters. `catch_up` folds downtime into one round,
        which is what reports a job the restart interrupted.
        """
        await ctx.notify(current)

    ctx.schedule("notifications", "* * * * *", scan_notices, catch_up=True)

    # ---------------------------------------------------------------- ticket 06: plan + confirm --
    # Everything below is additive and registered last, so the three tickets editing this file
    # in parallel (05 deletion, 06 plan, 07 notify) meet at one contiguous hunk at the end.

    async def submit_plan(request):
        """Queue one `plan` job: the whole vault, or one topic/task/question the user typed.

        The candidates are read *here*, at submit time, and snapshotted into the job's `input`.
        Two reasons: the parse step later filters the model's answer against exactly these paths
        (the spec's 解析时再过滤一次), and the prompt can hand the model the metadata it needs
        instead of making it spend steps re-reading the vault. `scope` defaults to `vault`, which
        is the spec's "输入是范围（默认全库）".
        """
        data = await json_object(request)
        scope = data.get("scope", "vault")
        if scope not in PLAN_SCOPES:
            raise ValueError(f"scope 必须是 {', '.join(PLAN_SCOPES)} 之一")
        text = None
        if scope == "topic":
            text = _text(data.get("text"), "主题 / 任务 / 问题")
        candidates = (await visible_candidates(ctx))[:MAX_PLAN_CANDIDATES]
        if not candidates:
            raise ValueError("库里还没有可规划的笔记")
        payload = {
            "prompt": build_plan_prompt(scope=scope, text=text, candidates=candidates),
            "scope": scope,
            "text": text,
            "candidates": [candidate["path"] for candidate in candidates],
        }
        job_id = ctx.jobs.submit(
            PLAN,
            payload,
            # The metadata-only guarantee. Not a prompt instruction: the engine removes every
            # schema not on this list from the model's tool table before the first call, and
            # refuses a call to one by name. See `PLAN_ALLOW_TOOLS` for why it is an allow-list.
            allow_tools=PLAN_ALLOW_TOOLS,
        )
        return {"id": job_id, "scope": scope, "text": text,
                "candidate_count": len(candidates)}

    ctx.http("/plan", submit_plan, method="POST")

    async def confirm_cluster(request):
        """Turn one confirmed cluster into one `synthesize` job - one per cluster, by design.

        Confirming several clusters means several of these calls, each an independent run with
        its own operation, its own snapshot and its own report. Merging them into a single job
        would make one cluster's failure cost the others, and its report would no longer say
        which mature note belongs to which cluster.

        The checked paths are the user's edit of the cluster: they may add a note the plan left
        out and drop one it included. Every path is resolved and hashed here, so a note that
        vanished or that the AI may not see is refused before a job exists - `_hash_of` asks
        `outline`, which is index-independent but path-guarded, and `visible_candidates` is what
        decides visibility; a path outside it is refused with the same sentence an empty folder
        gets, so the page can show the server's own reason.
        """
        data = await json_object(request)
        cluster = _text(data.get("cluster"), "主题簇名称")
        topic = data.get("text")
        if topic is not None:
            topic = _text(topic, "主题 / 任务 / 问题")
        picked = _paths(data.get("paths"))
        visible = {candidate["path"] for candidate in await visible_candidates(ctx)}
        hidden = [path for path in picked if path not in visible]
        if hidden:
            raise ValueError(
                f"这些笔记不可用于整理：{', '.join(hidden)}"
                "（不在库内，或被 AI 排除）"
            )
        sources = [{"path": path, "content_hash": await _hash_of(ctx, path)} for path in picked]
        folder = await folder_setting(ctx)
        payload = {
            "prompt": build_confirm_prompt(
                folder=folder, cluster=cluster, topic=topic, sources=sources
            ),
            "entry": "paths",
            "folder": folder,
            "material": None,
            "target": None,
            "sources": sources,
            "cluster": cluster,
            "topic": topic,
        }
        job_id = ctx.jobs.submit(SYNTHESIZE, payload, exclude_tools=("delete",))
        return {"id": job_id, "cluster": cluster, "source_count": len(sources),
                "sources": sources}

    ctx.http("/confirm", confirm_cluster, method="POST")
