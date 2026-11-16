"""Markdown task records. The current file is always authoritative."""

from datetime import datetime
from pathlib import PurePosixPath

import yaml


def parse_task(text, path):
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise ValueError("task requires frontmatter")
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        raise ValueError("unclosed task frontmatter")
    props = yaml.safe_load("".join(lines[1:end]))
    if not isinstance(props, dict):
        raise ValueError("task frontmatter must be a mapping")
    for field in ("id", "title"):
        if not isinstance(props.get(field), str) or not props[field].strip():
            raise ValueError(f"{field} must be nonempty text")
    if props.get("status") not in ("todo", "doing", "done"):
        raise ValueError("status must be todo, doing or done")
    due = props.get("due_at")
    if isinstance(due, datetime):
        due = due.isoformat()
    if due is not None:
        if not isinstance(due, str):
            raise ValueError("due_at must be an offset ISO timestamp or null")
        try:
            parsed = datetime.fromisoformat(due)
        except ValueError:
            raise ValueError("due_at must be an offset ISO timestamp or null") from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("due_at must include a UTC offset")
    parent = props.get("parent")
    if parent is not None and (not isinstance(parent, str) or not parent.strip()):
        raise ValueError("parent must be a task ID or null")
    return {"id": props["id"], "title": props["title"], "status": props["status"],
            "due_at": due, "parent": parent, "path": path, "body": "".join(lines[end + 1:])}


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


def setup(ctx):
    async def query() -> dict:
        return await list_tasks(ctx.vault)

    async def http_query(request):
        return await query()

    ctx.tools("list_tasks", query, description="List all valid Markdown tasks and report invalid records. Read only.", readonly=True)
    ctx.http("/tasks", http_query)
