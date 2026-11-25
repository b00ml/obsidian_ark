"""The `checkpoint`, `resume` and `threads` tools: one thread file per topic under `ark/threads/`."""

import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core import context
from ark_core import contract
from ark_core.config import Config
from ark_core.extract import extract
from ark_core.history import WRITE_LOCK, commit_paths, head_commit, one_line

SECTIONS = ("当前假设", "未决问题", "待定决策", "下一步", "已确认")
FRONTMATTER_KEYS = ("thread", "title", "status", "updated", "updated_by")
Status = Literal["active", "parked", "done"]

THREADS_DIR = "ark/threads"
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
PENDING_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")
FRONT = re.compile(r"---\n(.*?)\n---\n(.*)", re.DOTALL)


def _slug(thread: str) -> str:
    if not SLUG.fullmatch(thread):
        raise ToolError(f"invalid thread name {thread!r}: use a-z, 0-9, '-' and '_', start with a letter or digit, at most 64 characters")
    return thread


def _pending_id(value: str) -> str:
    if not PENDING_ID.fullmatch(value):
        raise ToolError(f"invalid pending id {value!r}: use a-z, 0-9, '-' and '_', start with a letter or digit, at most 128 characters")
    return value


def _rev(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _read(path: Path) -> str | None:
    if not path.is_file():
        return None
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def _split(text: str) -> tuple[dict[str, str], str] | None:
    """Split a file into frontmatter and body; None if it has no frontmatter."""
    match = FRONT.fullmatch(text)
    if not match:
        return None
    front: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        front[key.strip()] = value.strip()
    return front, match.group(2)


def _sections_of(body: str) -> dict[str, str]:
    """The `## <section>` blocks present in `body`, by section name."""
    lines: dict[str, list[str]] = {}
    current: str | None = None
    for line in body.splitlines():
        if line.startswith("## ") and line[3:].strip() in SECTIONS:
            current = line[3:].strip()
            lines[current] = []
        elif current:
            lines[current].append(line)
    return {name: "\n".join(content).strip() for name, content in lines.items()}


def _parse(text: str) -> tuple[dict[str, str], dict[str, str]] | None:
    """Split a thread file into frontmatter and the five sections; None if it is not a thread file."""
    split = _split(text)
    if split is None:
        return None
    found = _sections_of(split[1])
    return split[0], {name: found.get(name, "") for name in SECTIONS}


def _render(front: dict[str, str], sections: dict[str, str]) -> str:
    head = "\n".join(f"{key}: {front[key]}" for key in FRONTMATTER_KEYS)
    body = "\n\n".join(f"## {name}\n\n{sections[name]}".rstrip() for name in SECTIONS)
    return f"---\n{head}\n---\n\n{body}\n"


def _render_pending(front: dict[str, str], patch: dict[str, str]) -> str:
    head = "\n".join(f"{key}: {value}" for key, value in front.items())
    body = "\n\n".join(f"## {name}\n\n{content}".rstrip() for name, content in patch.items())
    return f"---\n{head}\n---\n\n{body}\n"


def _host_slug(host: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", host.lower()).strip("-")[:40] or "unknown"


def _check_patch(state_patch: dict[str, str]) -> None:
    unknown = [name for name in state_patch if name not in SECTIONS]
    if unknown:
        raise ToolError(f"unknown section {', '.join(unknown)}; the sections are {', '.join(SECTIONS)}")
    for name, content in state_patch.items():
        if any(line.rstrip() == f"## {section}" for line in content.splitlines() for section in SECTIONS):
            raise ToolError(f"section {name} contains a line that looks like a section heading")


def register(mcp: MCPServer, config: Config, context_sources: context.ContextSources) -> None:
    def thread_path(slug: str) -> Path:
        return config.vault / THREADS_DIR / f"{slug}.md"

    def load(slug: str) -> tuple[str, dict[str, str], dict[str, str]] | None:
        text = _read(thread_path(slug))
        if text is None:
            return None
        parsed = _parse(text)
        if parsed is None:
            raise ToolError(f"thread file is not readable: {slug}")
        return text, parsed[0], parsed[1]

    def pending_dir(slug: str) -> Path:
        return config.vault / THREADS_DIR / f"{slug}.pending"

    @mcp.tool(meta=contract.contract(contract.VAULT_WRITE, contract.CORE))
    def checkpoint(
        thread: str,
        state_patch: dict[str, str] | None = None,
        base_rev: str | None = None,
        title: str | None = None,
        status: Status | None = None,
        resolves: list[str] | None = None,
        excerpt: str | None = None,
        host: str = "unknown",
    ) -> dict[str, Any]:
        """Save thread progress into ark/threads/<thread>.md and commit it. `state_patch` maps section names (当前假设, 未决问题, 待定决策, 下一步, 已确认) to new text; sections not given stay as they are. For an existing thread pass `base_rev`, the `rev` from the last `resume` or `checkpoint`. If `base_rev` is missing or not the current `rev`, the thread is left unchanged and the update is stored as a pending update (`status` is `pending`): show it to the user so they can merge. After merging, save the merged sections with the current `rev` and `resolves`, the ids of the pending updates that were merged; they are deleted in the same commit. Returns `status` (`saved` or `pending`), the thread's current `rev`, the `commit` id of the commit it made and a `message`. `excerpt` is what the user themselves said in this session that may matter across topics (not the whole conversation); it is used once for memory extraction and never stored. The reply's `extraction` is `done` with new entry `ids`, `skipped` or `failed` with a `reason`; it never changes whether the checkpoint was saved."""
        saved = save_checkpoint(thread, state_patch, base_rev, title, status, resolves, host)
        # After the write lock is released: the model call is slow and the checkpoint is already committed.
        return {**saved, "extraction": extract(config, _slug(thread), one_line(host, "host"), excerpt)}

    def save_checkpoint(
        thread: str,
        state_patch: dict[str, str] | None = None,
        base_rev: str | None = None,
        title: str | None = None,
        status: Status | None = None,
        resolves: list[str] | None = None,
        host: str = "unknown",
    ) -> dict[str, str]:
        """The committed part of `checkpoint`: save the thread, or keep a stale update as pending."""
        slug = _slug(thread)
        patch = state_patch or {}
        _check_patch(patch)
        host = one_line(host, "host")
        title = one_line(title, "title") if title is not None else None
        resolved = list(dict.fromkeys(_pending_id(i) for i in resolves or []))
        if not patch and title is None and status is None:
            raise ToolError("nothing to save: give state_patch, title or status")
        now = datetime.now().astimezone()
        with WRITE_LOCK:
            current = load(slug)
            if current is not None and base_rev != _rev(current[0]):
                return save_pending(slug, current[0], patch, base_rev, title, status, host, now)
            if current is None:
                front = {"thread": slug, "title": slug, "status": "active"}
                sections = dict.fromkeys(SECTIONS, "")
            else:
                _, front, sections = current
            gone = []
            for pending_id in resolved:
                if not (pending_dir(slug) / f"{pending_id}.md").is_file():
                    raise ToolError(f"no such pending update: {pending_id}")
                gone.append(f"{THREADS_DIR}/{slug}.pending/{pending_id}.md")
            if title:
                front["title"] = title
            if status:
                front["status"] = status
            front["updated"] = now.isoformat(timespec="seconds")
            front["updated_by"] = host
            sections.update({name: content.strip() for name, content in patch.items()})
            content = _render(front, sections)

            def apply() -> None:
                target = thread_path(slug)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content.encode("utf-8"))
                for rel in gone:
                    (config.vault / rel).unlink()
                if gone and not any(pending_dir(slug).iterdir()):
                    pending_dir(slug).rmdir()

            commit_paths(config, host, "checkpoint", slug, [f"{THREADS_DIR}/{slug}.md", *gone], apply)
            return {"thread": slug, "status": "saved", "thread_status": front["status"], "rev": _rev(content), "commit": head_commit(config.vault), "message": f"saved: checkpoint {slug} is committed"}

    def save_pending(
        slug: str,
        text: str,
        patch: dict[str, str],
        base_rev: str | None,
        title: str | None,
        status: str | None,
        host: str,
        now: datetime,
    ) -> dict[str, str]:
        stamp, name = now.strftime("%Y%m%d-%H%M%S"), _host_slug(host)
        pending_id, n = f"{stamp}-{name}", 1
        while (pending_dir(slug) / f"{pending_id}.md").exists():
            n += 1
            pending_id = f"{stamp}-{name}-{n}"
        front = {"thread": slug, "host": host, "base_rev": base_rev or "", "created": now.isoformat(timespec="seconds")}
        if title:
            front["title"] = title
        if status:
            front["status"] = status
        content = _render_pending(front, {name: value.strip() for name, value in patch.items()})
        rel = f"{THREADS_DIR}/{slug}.pending/{pending_id}.md"

        def apply() -> None:
            target = config.vault / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content.encode("utf-8"))

        commit_paths(config, host, "checkpoint", f"{slug} (pending)", [rel], apply)
        return {
            "thread": slug,
            "status": "pending",
            "pending_id": pending_id,
            "rev": _rev(text),
            "commit": head_commit(config.vault),
            "message": f"pending: {slug} changed since base_rev, so the thread was not updated and this update was kept as pending update {pending_id}; it needs to be merged: show the user the thread and the pending update, then checkpoint the merged result with the current rev and resolves=[{pending_id!r}]",
        }

    def pending_updates(slug: str) -> list[dict[str, Any]]:
        found = []
        for file in sorted(pending_dir(slug).glob("*.md")):
            text = _read(file)
            split = _split(text) if text is not None else None
            if split is None or not PENDING_ID.fullmatch(file.stem):
                continue
            front = split[0]
            found.append(
                {
                    "id": file.stem,
                    "host": front.get("host", ""),
                    "created": front.get("created", ""),
                    "base_rev": front.get("base_rev", ""),
                    "title": front.get("title"),
                    "status": front.get("status"),
                    "state_patch": _sections_of(split[1]),
                }
            )
        return found

    def listing(wanted: str) -> list[dict[str, str]]:
        found = []
        for file in sorted((config.vault / THREADS_DIR).glob("*.md")):
            text = _read(file)
            parsed = _parse(text) if text is not None else None
            if parsed is None or parsed[0].get("status") != wanted:
                continue
            front = parsed[0]
            found.append(
                {
                    "slug": file.stem,
                    "title": front.get("title", file.stem),
                    "status": front["status"],
                    "updated": front.get("updated", ""),
                    "updated_by": front.get("updated_by", ""),
                    "pending": str(len(list(pending_dir(file.stem).glob("*.md")))),
                }
            )
        return sorted(found, key=lambda t: t["updated"], reverse=True)

    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def threads(status: Status = "active") -> list[dict[str, str]]:
        """List thread files with the given status (default active): slug, title, status, last update time, the host that saved it and `pending`, the number of pending updates waiting to be merged."""
        return listing(status)

    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def resume(thread: str | None = None, budget: int = 2000) -> dict[str, Any]:
        """Get the saved progress of a thread and its `rev`. Without `thread`: the only active thread, or just a `candidates` list when several are active (ask the user which one), or an empty checkpoint when none is. Always carries the confirmed long-term `memory` and, within what is left of `budget`, the enabled plugins' context texts. Within `budget` estimated tokens: memory is cut first, then the checkpoint (its sections, the pending updates and the candidate list all count), then the plugin contexts; `truncated` names what was cut."""
        empty: dict[str, Any] = {"thread": None, "state": None, "rev": None, "candidates": []}
        plugin_entries = context_sources.entries() if context_sources else []
        if thread is None:
            active = listing("active")
            if len(active) != 1:
                return context.with_memory(config, {**empty, "candidates": active}, budget, plugin_entries)
            slug = active[0]["slug"]
        else:
            slug = _slug(thread)
        loaded = load(slug)
        if loaded is None:
            raise ToolError(f"no such thread: {slug}")
        text, front, sections = loaded
        pending = pending_updates(slug)
        hint = f"{len(pending)} pending update(s) were saved from stale copies of this thread and are not in `state`: show them to the user, merge them into the sections, then checkpoint the merged result with this `rev` and `resolves` set to their ids" if pending else ""
        return context.with_memory(config, {
            "thread": {"slug": slug, "title": front.get("title", slug), "status": front.get("status", ""), "updated": front.get("updated", ""), "updated_by": front.get("updated_by", "")},
            "state": sections,
            "rev": _rev(text),
            "pending": pending,
            "pending_hint": hint,
            "candidates": [],
        }, budget, plugin_entries)
