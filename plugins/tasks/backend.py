"""Markdown task records. The current file is always authoritative."""

import uuid
from datetime import datetime, timezone
from pathlib import PurePosixPath

import yaml

STATUSES = ("todo", "doing", "done")


def parse_due_at(value):
    """A nullable offset-aware timestamp, refused rather than guessed."""
    if value is None:
        return None
    if isinstance(value, datetime):
        value = value.isoformat()
    if not isinstance(value, str):
        raise ValueError("due_at must be an offset ISO timestamp or null")
    try:
        due = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("due_at must be an offset ISO timestamp or null") from None
    if due.tzinfo is None or due.utcoffset() is None:
        raise ValueError("due_at must include a UTC offset")
    return due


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
    props, body = _split(text)
    for field in ("id", "title"):
        if not isinstance(props.get(field), str) or not props[field].strip():
            raise ValueError(f"{field} must be nonempty text")
    if props.get("status") not in STATUSES:
        raise ValueError("status must be todo, doing or done")
    due = parse_due_at(props.get("due_at"))
    parent = props.get("parent")
    if parent is not None and (not isinstance(parent, str) or not parent.strip()):
        raise ValueError("parent must be a task ID or null")
    return {"id": props["id"], "title": props["title"], "status": props["status"],
            "due_at": None if due is None else due.isoformat(), "parent": parent,
            "path": path, "body": body}


async def list_tasks(vault):
    records, problems, duplicate = {}, [], set()
    for path in vault.paths():
        if PurePosixPath(path).name in ("context.md", "settings.md", "scheduler.md", "notifications.md"):
            continue
        try:
            task = parse_task(await vault.read(path), path)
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


async def create_task(vault, title, due_at, description):
    """Create one task note: system ID, default todo, explicit-offset due time, body description."""
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title must be nonempty text")
    if description is not None and not isinstance(description, str):
        raise ValueError("description must be text or null")
    due = parse_due_at(due_at)
    record = {"id": _new_id({task["id"] for task in (await list_tasks(vault))["tasks"]}),
              "title": title.strip(), "status": "todo",
              "due_at": None if due is None else due.isoformat(), "parent": None}
    body = "" if description is None else description
    note = f"---\n{yaml.safe_dump(record, sort_keys=False, allow_unicode=True)}---\n{body}"
    path = await vault.write(f"{record['id']}.md", note)
    return {**record, "path": path, "body": body}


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
    unknown = sorted(set(changes) - {"title", "status", "due_at", "parent", "description"})
    if unknown:
        raise ValueError(f"unknown change fields: {unknown}")
    tasks = (await list_tasks(vault))["tasks"]
    current = next((t for t in tasks if t["id"] == task_id), None)
    if current is None:
        raise ValueError(f"task does not exist: {task_id}")
    updates, body = {}, current["body"]
    if "title" in changes:
        if not isinstance(changes["title"], str) or not changes["title"].strip():
            raise ValueError("title must be nonempty text")
        updates["title"] = changes["title"].strip()
    if "status" in changes:
        if changes["status"] not in STATUSES:
            raise ValueError("status must be todo, doing or done")
        updates["status"] = changes["status"]
    if "due_at" in changes:
        due = parse_due_at(changes["due_at"])
        updates["due_at"] = None if due is None else due.isoformat()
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
    text = await vault.read(current["path"])
    props, _ = _split(text)
    note = f"---\n{yaml.safe_dump({**props, **updates}, sort_keys=False, allow_unicode=True)}---\n{body}"
    await vault.write(vault.relative(current["path"]), note, mode="overwrite")
    return parse_task(await vault.read(current["path"]), current["path"])


def setup(ctx):
    async def query() -> dict:
        return await list_tasks(ctx.vault)

    async def http_query(request):
        return await query()

    ctx.tools("list_tasks", query, description="List all valid Markdown tasks and report invalid records. Read only.", readonly=True)
    ctx.http("/tasks", http_query)

    async def create(title, due_at=None, description=None) -> dict:
        return await create_task(ctx.vault, title, due_at, description)

    async def http_create(request):
        try:
            data = await request.json()
        except ValueError:
            raise ValueError("request body must be JSON") from None
        if not isinstance(data, dict):
            raise ValueError("request body must be a JSON object")
        return await create_task(ctx.vault, data.get("title"), data.get("due_at"), data.get("description"))

    ctx.tools("create_task", create, description=(
        "Create a Markdown task in the vault. Returns the task ID, note path and final fields. "
        "The system generates the ID; the task starts as todo; `due_at` is optional and must carry "
        "an explicit UTC offset; the description becomes the note body."))
    ctx.http("/tasks", http_create, method="POST")

    async def update(id: str, changes: dict) -> dict:
        return await update_task(ctx.vault, id, changes)

    async def http_update(request):
        try:
            data = await request.json()
        except ValueError:
            raise ValueError("request body must be JSON") from None
        if not isinstance(data, dict):
            raise ValueError("request body must be a JSON object")
        return await update_task(ctx.vault, data.get("id"),
                                 {key: value for key, value in data.items() if key != "id"})

    ctx.tools("update_task", update, description=(
        "Update one Markdown task by `id`. `changes` holds only the fields to move: title, "
        "status (todo/doing/done), due_at (offset ISO timestamp; null clears it), parent "
        "(an existing task ID; null clears it), description (the note body; null clears it). "
        "Unknown frontmatter and other parts of the note are kept. Returns the saved task "
        "fields read back from the file."))
    ctx.http("/tasks", http_update, method="PATCH")
