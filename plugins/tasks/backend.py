"""Markdown task records. The current file is always authoritative."""

import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import PurePosixPath

import yaml
from pydantic import MISSING

STATUSES = ("todo", "doing", "done")

LOG = logging.getLogger("ark.plugins.tasks")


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


def parse_tags(value, field):
    """Nonempty distinct strings in order, refused rather than guessed; `field` names it in errors.

    Values are kept verbatim - never stripped or rewritten - so a hand-written
    vocabulary survives exactly as the user spelled it; only blank (whitespace-only)
    elements and non-string elements are refused. An empty list is valid and means
    "no tags" just like null."""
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


def _split(text):
    """Raw frontmatter properties and body of a note; both sides of one contract."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise ValueError("task requires frontmatter")
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        raise ValueError("unclosed task frontmatter")
    props = yaml.safe_load("".join(lines[1:end]))
    if not isinstance(props, dict):
        raise ValueError("task frontmatter must be a mapping")
    return props, "".join(lines[end + 1:])


def parse_task(text, path):
    """Return the task and its tag problem, if any; invalid core fields still raise."""
    props, body = _split(text)
    for field in ("id", "title"):
        if not isinstance(props.get(field), str) or not props[field].strip():
            raise ValueError(f"{field} must be nonempty text")
    if props.get("status") not in STATUSES:
        raise ValueError("status must be todo, doing or done")
    due = parse_offset_at(props.get("due_at"), "due_at")
    start = parse_offset_at(props.get("start_at"), "start_at")
    created = parse_offset_at(props.get("created_at"), "created_at")
    completed = parse_offset_at(props.get("completed_at"), "completed_at")
    parent = props.get("parent")
    if parent is not None and (not isinstance(parent, str) or not parent.strip()):
        raise ValueError("parent must be a task ID or null")
    tag_error = None
    try:
        tags = parse_tags(props.get("tags"), "tags")
    except ValueError as e:
        tags, tag_error = None, str(e)
    task = {"id": props["id"], "title": props["title"], "status": props["status"],
            "due_at": None if due is None else due.isoformat(), "parent": parent,
            "start_at": None if start is None else start.isoformat(),
            "created_at": None if created is None else created.isoformat(),
            "completed_at": None if completed is None else completed.isoformat(),
            "tags": tags,
            "path": path, "body": body}
    return task, tag_error


async def list_tasks(vault):
    records, problems, duplicate = {}, [], set()
    for path in vault.paths():
        parts = PurePosixPath(path).parts
        if parts[-1] in ("context.md", "settings.md", "scheduler.md", "notifications.md") \
                or "reviews" in parts[:-1]:
            continue  # reserved plugin notes and the whole reserved reviews/ tree: never tasks
        try:
            text = await vault.read(vault.relative(path))
            task, tag_error = parse_task(text, path)
            if tag_error is not None:
                problems.append({"path": path, "error": tag_error})
            if task["id"] in records:
                duplicate.add(task["id"])
                raise ValueError(f"duplicate task ID: {task['id']}")
            records[task["id"]] = task
        except (ValueError, yaml.YAMLError, OSError) as e:
            problems.append({"path": path, "error": str(e)})
    for task_id in duplicate:
        task = records.pop(task_id)
        problems.append({"path": task["path"], "error": f"duplicate task ID: {task_id}"})
    invalid = set()
    for task in records.values():
        seen = {task["id"]}
        parent = task["parent"]
        while parent is not None:
            if parent not in records or parent in seen:
                invalid.add(task["id"])
                problems.append({"path": task["path"], "error": "parent must exist without cycles"})
                break
            seen.add(parent)
            parent = records[parent]["parent"]
    return {"tasks": sorted((t for key, t in records.items() if key not in invalid), key=lambda t: t["id"]),
            "problems": sorted(problems, key=lambda p: p["path"])}


def _new_id(existing):
    for _ in range(5):
        candidate = f"t-{datetime.now(timezone.utc):%Y%m%d}-{uuid.uuid4().hex[:8]}"
        if candidate not in existing:
            return candidate
    raise ValueError("could not generate an unused task ID")


async def create_task(vault, title, due_at, description, parent=None, start_at=None, tags=MISSING):
    """Create one task note: system ID, default todo, explicit-offset due time, body description.

    `parent` is an internal seam for split_task; the public create entry always starts
    orphans. `start_at` and `tags` are only written when the caller passes one (plan and
    split never do - no start window and no organization is inferred); the reminder
    contract stays due_at's alone.
    """
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title must be nonempty text")
    if description is not None and not isinstance(description, str):
        raise ValueError("description must be text or null")
    due = parse_offset_at(due_at, "due_at")
    start = parse_offset_at(start_at, "start_at")
    record = {"id": _new_id({task["id"] for task in (await list_tasks(vault))["tasks"]}),
              "title": title.strip(), "status": "todo",
              "due_at": None if due is None else due.isoformat(), "parent": parent,
              "start_at": None if start is None else start.isoformat(),
              "created_at": datetime.now().astimezone().isoformat()}
    if tags is not MISSING:
        record["tags"] = parse_tags(tags, "tags")
    body = "" if description is None else description
    note = f"---\n{yaml.safe_dump(record, sort_keys=False, allow_unicode=True)}---\n{body}"
    path = await vault.write(f"{record['id']}.md", note)
    return {**record, "tags": record.get("tags"), "path": path, "body": body}


async def update_task(vault, task_id, changes):
    """Apply the provided-field changes to one task note; the saved file is the answer.

    Only the fields present in `changes` move; a null clears a nullable field. The note
    is recomposed from the current file, so unknown frontmatter keys and the handwritten
    body survive unless this update changes them.
    """
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError("id must be a task ID")
    if not isinstance(changes, dict) or not changes:
        raise ValueError("changes must be a nonempty object of fields to change")
    unknown = sorted(set(changes) - {"title", "status", "due_at", "start_at", "parent",
                                     "description", "tags"})
    if unknown:
        raise ValueError(f"unknown change fields: {unknown}")
    tasks = (await list_tasks(vault))["tasks"]
    current = next((t for t in tasks if t["id"] == task_id), None)
    if current is None:
        raise ValueError(f"task does not exist: {task_id}")
    updates, body = {}, current["body"]
    clear_completed = False
    if "title" in changes:
        if not isinstance(changes["title"], str) or not changes["title"].strip():
            raise ValueError("title must be nonempty text")
        updates["title"] = changes["title"].strip()
    if "status" in changes:
        if changes["status"] not in STATUSES:
            raise ValueError("status must be todo, doing or done")
        if changes["status"] == "done":
            # an explicit API completion stamps the moment; a hand-written value is kept
            if current["completed_at"] is None:
                updates["completed_at"] = datetime.now().astimezone().isoformat()
        elif current["status"] == "done":
            clear_completed = True  # leaving done removes the completion time
        updates["status"] = changes["status"]
    if "due_at" in changes:
        due = parse_offset_at(changes["due_at"], "due_at")
        updates["due_at"] = None if due is None else due.isoformat()
    if "start_at" in changes:
        start = parse_offset_at(changes["start_at"], "start_at")
        updates["start_at"] = None if start is None else start.isoformat()
    if "tags" in changes:
        # explicit list writes it deduplicated in order, null clears to `tags: null`,
        # an absent key leaves the hand-written list alone
        updates["tags"] = parse_tags(changes["tags"], "tags")
    if "parent" in changes:
        parent = changes["parent"]
        if parent is not None:
            if not isinstance(parent, str) or not parent.strip():
                raise ValueError("parent must be a task ID or null")
            parent = parent.strip()
            if parent == task_id:
                raise ValueError("a task cannot be its own parent")
            if not any(t["id"] == parent for t in tasks):
                raise ValueError(f"parent task does not exist: {parent}")
            walker = parent
            while walker is not None:
                if walker == task_id:
                    raise ValueError("parent would create a cycle")
                walker = next((t["parent"] for t in tasks if t["id"] == walker), None)
        updates["parent"] = parent
    if "description" in changes:
        if changes["description"] is not None and not isinstance(changes["description"], str):
            raise ValueError("description must be text or null")
        body = "" if changes["description"] is None else changes["description"]
    text = await vault.read(vault.relative(current["path"]))
    props, _ = _split(text)
    if clear_completed:
        props = {key: value for key, value in props.items() if key != "completed_at"}
    note = f"---\n{yaml.safe_dump({**props, **updates}, sort_keys=False, allow_unicode=True)}---\n{body}"
    await vault.write(vault.relative(current["path"]), note, mode="overwrite")
    saved, _ = parse_task(await vault.read(vault.relative(current["path"])), current["path"])
    return saved


_PLAN_SHAPE = ("Reply with JSON only, shaped "
               '{"tasks": [{"title": "...", "description": "..."}]}. Every title is one concrete action; '
               "descriptions are optional. Do not invent deadlines.")
PLAN_SYSTEM = "You turn a goal into a flat list of independent todo tasks. " + _PLAN_SHAPE


def parse_plan(content, what="task plan"):
    """The whole model output is validated before any task note is written."""

    def invalid(reason):
        return ValueError(f"model output is not a valid {what}: {reason}")

    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        raise invalid("the reply must be JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list) or not data["tasks"]:
        raise invalid("tasks must be a nonempty list")
    plan = []
    for item in data["tasks"]:
        if not isinstance(item, dict):
            raise invalid("every task must be an object")
        title, description = item.get("title"), item.get("description")
        if not isinstance(title, str) or not title.strip():
            raise invalid("every task needs a nonempty title")
        if description is not None and not isinstance(description, str):
            raise invalid("description must be text or null")
        plan.append({"title": title, "description": description})
    return plan


async def plan_tasks(vault, llm, goal, constraints):
    """Validate the complete model plan, then create each task as an independent todo.

    No deadline is inferred (due_at stays null) and existing tasks are never touched; a
    refused plan leaves no writes behind while spent model usage stays recorded.
    """
    if not isinstance(goal, str) or not goal.strip():
        raise ValueError("goal must be nonempty text")
    if constraints is not None and not isinstance(constraints, str):
        raise ValueError("constraints must be text or null")
    prompt = goal.strip() + ("" if constraints is None else f"\n\nConstraints:\n{constraints.strip()}")
    plan = parse_plan(await llm.complete(PLAN_SYSTEM, prompt))
    tasks = [await create_task(vault, item["title"], None, item["description"]) for item in plan]
    return {"goal": goal.strip(), "tasks": tasks}


def _by_due(record):
    """Sort key for due-timed lists: the absolute due time, then the stable ID."""
    return (parse_offset_at(record["due_at"], "due_at"), record["id"])


def _by_activity(record):
    """Sort key for the pending list: dated tasks by due time first, undated after, by ID.

    The first element separates the dated group from the undated one, so the `None`
    second element is only ever compared against another `None` (equal, never ordered).
    """
    due = parse_offset_at(record["due_at"], "due_at")
    return (due is None, due, record["id"])


def today_lists(tasks, now):
    """Unfinished due-timed tasks split into due-today and overdue.

    "Today" is the date the task's own UTC offset gives its due time, and the same offset
    frames the scanning `now` for that comparison; overdue is the absolute comparison
    `due < now`, which covers earlier today and every day before. Tasks without a due time
    stay in the board and the full query, never in these lists.
    """
    today, overdue = [], []
    for record in tasks:
        if record["status"] == "done" or record["due_at"] is None:
            continue
        due = parse_offset_at(record["due_at"], "due_at")
        if due < now:
            overdue.append(record)
        elif due.date() == now.astimezone(due.tzinfo).date():
            today.append(record)
    return {"today": sorted(today, key=_by_due), "overdue": sorted(overdue, key=_by_due)}


def review_frame(now, kind):
    """The period a review at `now` covers.

    Weekly and monthly reviews cover the period that has just fully ended - the ISO week
    (Monday first) one week back from `now`, or the previous calendar month - so a click
    after the boundary, days later, names the same file the scheduled runs used to write.
    A yearly review covers the whole year `now` is in: the ticket defines it as the full
    year's aggregation (the completed list of the current year), a living snapshot a
    later click overwrites. `label` is the file stem under `reviews/`.
    """
    if kind == "weekly":
        year, week, _ = (now - timedelta(days=7)).isocalendar()
        return {"kind": kind, "label": f"{year}-W{week:02d}",
                "start": date.fromisocalendar(year, week, 1), "end": date.fromisocalendar(year, week, 7)}
    if kind == "monthly":
        last = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
        return {"kind": kind, "label": f"{last.year}-{last.month:02d}",
                "start": last.replace(day=1).date(), "end": last.date()}
    if kind == "yearly":
        return {"kind": kind, "label": str(now.year), "start": date(now.year, 1, 1),
                "end": date(now.year, 12, 31)}
    raise ValueError(f"unknown review kind: {kind}")


def review_lists(records, now, frame):
    """The three deterministic sections of one review: completed, overdue, pending.

    A completion belongs to the period by the calendar date its own `completed_at` offset
    gives it - the same own-offset principle the today lists apply to due times - and a
    done note without that stamp stays out of the list rather than being guessed into one.
    Overdue is the unfinished with `due < now` (absolute comparison, as in `today_lists`);
    pending is the rest of the unfinished, so a task shows up in exactly one of the two.
    """
    completed, overdue, pending = [], [], []
    for record in records:
        if record["status"] == "done":
            stamp = parse_offset_at(record["completed_at"], "completed_at")
            if stamp is not None and frame["start"] <= stamp.date() <= frame["end"]:
                completed.append((stamp, record))
        elif record["due_at"] is not None and parse_offset_at(record["due_at"], "due_at") < now:
            overdue.append(record)
        else:
            pending.append(record)
    return {"completed": [record for _, record in sorted(completed, key=lambda pair: (pair[0], pair[1]["id"]))],
            "overdue": sorted(overdue, key=_by_due),
            "pending": sorted(pending, key=_by_activity)}


def _query_text(query):
    """The keyword filter as one validated, trimmed term; None when it constrains nothing."""
    if query is None:
        return None
    if not isinstance(query, str):
        raise ValueError("query must be a string or null")
    return query.strip() or None


def filter_records(records, tags, query):
    """The review scope: the records matching the optional tag and keyword filter.

    Tags reuse the contract's `parse_tags` validation (a list of nonempty strings or
    null; dedupe kept); a record matches when it carries **every** requested tag. The
    query is a case-insensitive substring over title and note body. Absent, null or
    blank arguments constrain nothing, so a request without them aggregates exactly
    as before. Invalid types are refused rather than guessed away.

    This backend path (casefold) is the authority for the records written into
    generated reviews. The existing Tasks asset response receives this runtime's
    casefold and whitespace data, but remains a local display filter, not a data source.
    """
    tags = parse_tags(tags, "tags") or []
    needle = _query_text(query)
    if needle:
        needle = needle.casefold()
    kept = []
    for record in records:
        record_tags = record.get("tags") or []
        if tags and not all(tag in record_tags for tag in tags):
            continue
        if needle is not None:
            haystack = f"{record.get('title') or ''}{record.get('body') or ''}".casefold()
            if needle not in haystack:
                continue
        kept.append(record)
    return kept


def review_scope(tags, query):
    """The one-line 口径 wording of the active filter; None when nothing constrains."""
    tags = parse_tags(tags, "tags") or []
    query = _query_text(query)
    clauses = []
    if tags:
        clauses.append("须带有标签 " + "+".join(tags))
    if query:
        clauses.append(f"标题或描述含关键词 “{query}”")
    return "；".join(clauses) if clauses else None


def render_review(frame, lists, scope=None):
    """The deterministic body of one review note: stats line, three sections, 口径 note.

    The generation moment is deliberately not part of the body: it stamps the
    frontmatter, so the aggregated content itself is reproducible byte for byte.
    `scope` names an active review filter; it only adds one 口径 line so a filtered
    report stays self-describing while an unfiltered one renders byte-identical.
    """
    def link(record):
        return f"[[{record['id']}|{record['title']}]]"

    titles = {"weekly": "周报", "monthly": "月报", "yearly": "年报"}
    lines = [f"# {frame['label']} 任务{titles[frame['kind']]}", "",
             f"覆盖 {frame['start']} 至 {frame['end']}。", "",
             f"本周期完成 {len(lists['completed'])} · 当前逾期 {len(lists['overdue'])} · "
             f"当前未完成 {len(lists['overdue']) + len(lists['pending'])}", ""]

    def section(heading, rows):
        lines.append(heading)
        lines.append("")
        lines.extend(rows or ["（无）"])
        lines.append("")

    section("## 本周期完成",
            [f"- {link(t)}（完成于 {parse_offset_at(t['completed_at'], 'completed_at').date()}）"
             for t in lists["completed"]])
    section("## 当前逾期",
            [f"- {link(t)}（截止 {t['due_at']}）" for t in lists["overdue"]])
    section("## 待办与进行中",
            [f"- [{t['status']}] {link(t)}" + (f"（截止 {t['due_at']}）" if t["due_at"] else "")
             for t in lists["pending"]])
    lines.append("## 口径")
    lines.append("")
    lines.append("- 完成时间取任务笔记的 `completed_at`（插件在任务经 API 置为 done 时写入），"
                 "按该时刻自身 UTC 偏移换算的日历日归入周期。")
    lines.append("- 手工完成的任务文件若缺失 `completed_at`，不在完成清单中。")
    lines.append("- 「当前逾期」与「待办与进行中」互斥：逾期任务只列在逾期一节。")
    if scope:
        lines.append(f"- 本篇聚合遵循回顾筛选：{scope}。")
    return "\n".join(lines)


def render_today(lists):
    """The standing-layer context text: deterministic, sorted, due times with their offsets."""
    lines = []
    for heading, name in (("## 今日到期", "today"), ("## 已逾期", "overdue")):
        if lists[name]:
            lines.append(heading)
            lines += [f"- [{t['status']}] {t['title']}（id: {t['id']}，截止 {t['due_at']}）"
                      for t in lists[name]]
    return "\n".join(lines) if lines else "今日无到期或逾期的任务。"


async def sync_today(ctx):
    """Recompute and publish the today context from the current task files.

    Reading is the only mandatory work; the publish writes only when the content moved.
    """
    records = (await list_tasks(ctx.vault))["tasks"]
    await ctx.context(render_today(today_lists(records, ctx.clock())))


PERIOD_KINDS = {"week": "weekly", "month": "monthly", "year": "yearly"}


async def generate_review(ctx, period, tags=None, query=None):
    """Generate one review note on demand for `period` (week, month or year), computed at
    the serving clock's current moment over the current task files.

    Every generation overwrites the period's file with a fresh frontmatter stamp, so one
    request is exactly one undoable `plugin:tasks` snapshot; the deterministic body means
    a repeat differs only in that stamp. There is no daily period and no model call.
    The optional `tags`/`query` scope (ticket oi-02) restricts every section to the
    matching records - the exported note follows the review filter the caller sees;
    without them the aggregation is unchanged. Returns the note's vault-relative path.
    """
    kind = PERIOD_KINDS.get(period) if isinstance(period, str) else None
    if kind is None:
        raise ValueError("period must be week, month or year")
    records = filter_records((await list_tasks(ctx.vault))["tasks"], tags, query)
    now = ctx.clock()
    frame = review_frame(now, kind)
    body = render_review(frame, review_lists(records, now, frame), scope=review_scope(tags, query))
    stamp = yaml.safe_dump({"generated_at": datetime.now().astimezone().isoformat(),
                            "period": frame["label"], "kind": kind},
                           sort_keys=False, allow_unicode=True)
    return await ctx.vault.write(f"reviews/{frame['label']}.md", f"---\n{stamp}---\n{body}",
                                 mode="overwrite")


SPLIT_SYSTEM = "You split an existing parent task into concrete child tasks. " + _PLAN_SHAPE


async def split_task(vault, llm, task_id, requirements):
    """Validate the parent and the complete model split, then create each child todo under it.

    The parent note, its status and its existing children are never touched; children stay
    due_at null (no deadline is inferred) and a refused split leaves no writes behind while
    spent model usage stays recorded. Children are brand-new notes under a validated acyclic
    parent, so no cycle can form.
    """
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError("task_id must be a task ID")
    if requirements is not None and not isinstance(requirements, str):
        raise ValueError("requirements must be text or null")
    tasks = (await list_tasks(vault))["tasks"]
    parent = next((t for t in tasks if t["id"] == task_id.strip()), None)
    if parent is None:
        raise ValueError(f"task does not exist: {task_id}")
    prompt = f'Parent task: "{parent["title"]}"\n{parent["body"]}'.rstrip()
    if requirements is not None:
        prompt += f"\n\nSplit requirements:\n{requirements.strip()}"
    children = parse_plan(await llm.complete(SPLIT_SYSTEM, prompt), "task split")
    records = [await create_task(vault, item["title"], None, item["description"], parent=parent["id"])
               for item in children]
    return {"parent": parent, "tasks": records}


def reminder_id(record):
    """The stable reminder identity: the task ID plus its due time. Dedup and confirmation
    key for one reminder of one task at one due time; a reschedule is a new reminder."""
    return f"{record['id']}@{record['due_at']}"


def due_tasks(records, now):
    """Unfinished tasks whose due time has arrived - the absolute offset-aware comparison
    `due <= now`, so the due moment itself reminds. No due time, no reminder; done, no
    reminder. Sorted by absolute due time then ID, one reminder each."""
    due = [record for record in records if record["status"] != "done"
           and record["due_at"] is not None and parse_offset_at(record["due_at"], "due_at") <= now]
    return sorted(due, key=lambda record: (parse_offset_at(record["due_at"], "due_at"), record["id"]))


def render_reminder(record):
    """The reminder body: the task title and its due time with the explicit offset."""
    return f"任务「{record['title']}」已到截止时间（{record['due_at']}）"


def current_reminders(ctx):
    """The producer callback for `ctx.notify`: the reminders owed to the user right now,
    recomputed from the current task files at every delivery round and every fetch - the
    file is the authority, so completion, deletion, hand edits and reschedules take effect
    before anything is served."""
    async def current():
        records = (await list_tasks(ctx.vault))["tasks"]
        return [{"id": reminder_id(record), "body": render_reminder(record), "path": record["path"]}
                for record in due_tasks(records, ctx.clock())]
    return current


async def setup(ctx):
    async def query() -> dict:
        return await list_tasks(ctx.vault)

    async def http_query(request):
        return await query()

    ctx.tools("list_tasks", query, description=(
        "List valid Markdown tasks and report note problems. Invalid tags are reported without "
        "excluding otherwise valid tasks. Read only."), side_effect="read")
    ctx.http("/tasks", http_query)

    async def today() -> dict:
        records = (await list_tasks(ctx.vault))["tasks"]
        return today_lists(records, ctx.clock())

    ctx.tools("today", today, description=(
        "List unfinished tasks that are due today and unfinished tasks already overdue, "
        "each judged by the task's own UTC offset and sorted by due time then ID. Read "
        "only; no model, no writes. Tasks without a due time stay in the full listing."), side_effect="read")

    async def create(title, due_at=None, description=None, start_at=None,
                     tags: list[str] | None | type(MISSING) = MISSING) -> dict:
        record = await create_task(ctx.vault, title, due_at, description, start_at=start_at, tags=tags)
        await sync_today(ctx)
        return record

    async def http_create(request):
        try:
            data = await request.json()
        except ValueError:
            raise ValueError("request body must be JSON") from None
        if not isinstance(data, dict):
            raise ValueError("request body must be a JSON object")
        record = await create_task(ctx.vault, data.get("title"), data.get("due_at"),
                                   data.get("description"), start_at=data.get("start_at"),
                                   tags=data.get("tags", MISSING))
        await sync_today(ctx)
        return record

    ctx.tools("create_task", create, description=(
        "Create a Markdown task in the vault. Returns the task ID, note path and final fields. "
        "The system generates the ID; the task starts as todo; `due_at` and `start_at` are "
        "optional and must carry an explicit UTC offset (start_at is the board's start window, "
        "never a reminder time); `tags` is an optional list of nonempty strings (the user's own "
        "organization words, kept verbatim, deduplicated in order); the description becomes the "
        "note body."), side_effect="vault_write")
    ctx.http("/tasks", http_create, method="POST")

    async def update(id: str, changes: dict) -> dict:
        record = await update_task(ctx.vault, id, changes)
        await sync_today(ctx)
        return record

    async def http_update(request):
        try:
            data = await request.json()
        except ValueError:
            raise ValueError("request body must be JSON") from None
        if not isinstance(data, dict):
            raise ValueError("request body must be a JSON object")
        record = await update_task(ctx.vault, data.get("id"),
                                   {key: value for key, value in data.items() if key != "id"})
        await sync_today(ctx)
        return record

    ctx.tools("update_task", update, description=(
        "Update one Markdown task by `id`. `changes` holds only the fields to move: title, "
        "status (todo/doing/done), due_at (offset ISO timestamp; null clears it), start_at "
        "(offset ISO timestamp; null clears it; absent leaves it alone), parent (an existing "
        "task ID; null clears it), description (the note body; null clears it), tags (a list "
        "of nonempty strings; null clears it; absent leaves the list alone). Unknown "
        "frontmatter and other parts of the note are kept. Returns the saved task fields "
        "read back from the file."), side_effect="vault_write")
    ctx.http("/tasks", http_update, method="PATCH")

    async def plan(goal, constraints=None) -> dict:
        result = await plan_tasks(ctx.vault, ctx.llm, goal, constraints)
        await sync_today(ctx)
        return result

    ctx.tools("plan_tasks", plan, description=(
        "Plan todo tasks from a goal with optional constraints: one budgeted model call drafts "
        "titles and descriptions, the complete plan is validated, then every task is created as an "
        "independent todo. No deadlines are inferred and existing tasks are never overwritten. "
        "Returns each task's ID, note path and final fields."), side_effect="vault_write")

    async def split(task_id: str, requirements=None) -> dict:
        result = await split_task(ctx.vault, ctx.llm, task_id, requirements)
        await sync_today(ctx)
        return result

    ctx.tools("split_task", split, description=(
        "Split one existing Markdown task by `task_id` into child tasks: one budgeted model call "
        "drafts child titles and descriptions, the complete result is validated, then every child "
        "is created as a todo under that parent. The parent's body, status and existing children "
        "are never overwritten, the parent is never marked done, and no deadlines are inferred. "
        "Returns the parent record and each child's ID, note path and final fields."), side_effect="vault_write")

    current = current_reminders(ctx)
    try:
        # arming registers the receiving routes on this producer and runs one delivery
        # round; a task already due at startup reminds here as its own plugin operation,
        # and the scans keep delivering from then on
        await ctx.notify(current)
    except Exception as e:
        LOG.warning("startup notification round failed: %s", e)

    try:
        await sync_today(ctx)  # the startup sync; a refused write must not disable the plugin
    except Exception as e:
        LOG.warning("startup today-context sync failed: %s", e)

    async def scan():
        await sync_today(ctx)
        await ctx.notify(current)

    # registered last, so the catch-up run can never race the startup writes over
    # context.md; reminders default to catch-up, so downtime folds into exactly one scan
    # whose handled-through cursor is persisted by the host
    ctx.schedule("scan", "* * * * *", scan, catch_up=True)

    async def http_generate(request):
        try:
            data = await request.json()
        except ValueError:
            raise ValueError("request body must be JSON") from None
        if not isinstance(data, dict):
            raise ValueError("request body must be a JSON object")
        return {"path": await generate_review(ctx, data.get("period"),
                                              tags=data.get("tags"), query=data.get("query"))}

    # reviews are made on demand (ticket ui-04): one POST is one overwrite of the
    # period's note, computed at the current moment - no scheduled registration, no model
    ctx.http("/reviews", http_generate, method="POST")
