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
"""

import json
import logging
import re

import yaml

LOG = logging.getLogger("ark.plugins.gardener")

#: The one setting the ticket pins: where new mature notes go (the spec's `整理/` default).
#: Declared as `folder` because a setting key must match `[A-Za-z][A-Za-z0-9_-]*`.
DEFAULT_FOLDER = "整理/"
SETTINGS_NOTE = "settings.md"

#: The job kind this ticket submits. `plan` is ticket 06's; the engine accepts any kind, so
#: nothing here needs to know about it yet.
SYNTHESIZE = "synthesize"

#: The three ways the workbench can name material. Each is a distinct input shape, so the job's
#: record (and the report's provenance) says which one the user chose.
ENTRIES = ("folder", "tag", "paths")
ENTRY_LABELS = {"folder": "指定目录", "tag": "指定标签", "paths": "手动多选"}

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
    """`[{path, absorbed_by, reason}]`; the shape only - ticket 05 owns what may be deleted."""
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


def job_view(record):
    """One job as the workbench reads it: the record's facts plus the report it produced.

    The report is taken from `result` when the finish callback has already filled it, and parsed
    from `result_text` when it has not. Both paths run the same pure function on the same text, so
    the answer cannot depend on which of the two writes a poll happened to land between - the
    engine writes the terminal record *before* the callback runs, and a page that raced that
    window would otherwise show "报告格式无效" for a perfectly good report.
    """
    stored = record.get("result")
    report = stored if isinstance(stored, dict) else parse_report(record.get("result_text"))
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


async def setup(ctx):
    """Register the setting, the job routes, the finish callback's report parse, and the notices."""

    ctx.settings({
        "folder": {
            "type": "string",
            "default": DEFAULT_FOLDER,
            "description": "新建成熟笔记写入的文件夹（vault 相对路径）",
        },
    })

    def on_finish(record):
        """Fill the record's structured `result` from the Skill's report fence, or leave it null."""
        return parse_report(record.get("result_text"))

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
            "jobs": [job_view(record) for record in ctx.jobs.list()],
        }

    ctx.http("/jobs", list_jobs)

    async def one_job(request):
        """One job by id. A query parameter, not `/jobs/<id>`: plugin routes match literally."""
        job_id = request.query_params.get("id")
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("需要一个作业 id")
        return {"job": job_view(ctx.jobs.get(job_id.strip()))}

    ctx.http("/job", one_job)

    async def list_notes(request):
        """The vault's notes as `{path, title}`, for the manual multi-select.

        Read-only and index-driven, so a note the AI may not see (an `ai_exclude` directory or
        `ark_ai: false`) never appears as a candidate - the same invisibility the job inherits.
        """
        rows = await _query(ctx, sort_by="path")
        return {"notes": [{"path": row["path"], "title": row["title"]} for row in rows]}

    ctx.http("/notes", list_notes)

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
