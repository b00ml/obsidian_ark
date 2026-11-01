"""The `checkpoint`, `resume` and `threads` tools: one thread file per topic under `ark/threads/`."""

import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core.config import Config
from ark_core.extract import extract
from ark_core.history import WRITE_LOCK, commit_paths

SECTIONS = ("当前假设", "未决问题", "待定决策", "下一步", "已确认")
FRONTMATTER_KEYS = ("thread", "title", "status", "updated", "updated_by")
Status = Literal["active", "parked", "done"]

THREADS_DIR = "ark/threads"
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
FRONT = re.compile(r"---\n(.*?)\n---\n(.*)", re.DOTALL)


def _slug(thread: str) -> str:
    if not SLUG.fullmatch(thread):
        raise ToolError(f"invalid thread name {thread!r}: use a-z, 0-9, '-' and '_', start with a letter or digit, at most 64 characters")
    return thread


def _one_line(value: str, what: str) -> str:
    if "\n" in value or "\r" in value:
        raise ToolError(f"{what} must be a single line")
    return value.strip()


def _rev(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _read(path: Path) -> str | None:
    if not path.is_file():
        return None
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def _parse(text: str) -> tuple[dict[str, str], dict[str, str]] | None:
    """Split a thread file into frontmatter and the five sections; None if it is not a thread file."""
    match = FRONT.fullmatch(text)
    if not match:
        return None
    front: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        front[key.strip()] = value.strip()
    sections = dict.fromkeys(SECTIONS, "")
    current: str | None = None
    lines: dict[str, list[str]] = {name: [] for name in SECTIONS}
    for line in match.group(2).splitlines():
        if line.startswith("## ") and line[3:].strip() in lines:
            current = line[3:].strip()
        elif current:
            lines[current].append(line)
    for name in SECTIONS:
        sections[name] = "\n".join(lines[name]).strip()
    return front, sections


def _render(front: dict[str, str], sections: dict[str, str]) -> str:
    head = "\n".join(f"{key}: {front[key]}" for key in FRONTMATTER_KEYS)
    body = "\n\n".join(f"## {name}\n\n{sections[name]}".rstrip() for name in SECTIONS)
    return f"---\n{head}\n---\n\n{body}\n"


def _check_patch(state_patch: dict[str, str]) -> None:
    unknown = [name for name in state_patch if name not in SECTIONS]
    if unknown:
        raise ToolError(f"unknown section {', '.join(unknown)}; the sections are {', '.join(SECTIONS)}")
    for name, content in state_patch.items():
        if any(line.rstrip() == f"## {section}" for line in content.splitlines() for section in SECTIONS):
            raise ToolError(f"section {name} contains a line that looks like a section heading")


def register(mcp: MCPServer, config: Config) -> None:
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

    @mcp.tool()
    def checkpoint(
        thread: str,
        state_patch: dict[str, str] | None = None,
        base_rev: str | None = None,
        title: str | None = None,
        status: Status | None = None,
        excerpt: str | None = None,
        host: str = "unknown",
    ) -> dict[str, Any]:
        """Save thread progress into ark/threads/<thread>.md and commit it. `state_patch` maps section names (当前假设, 未决问题, 待定决策, 下一步, 已确认) to new text; sections not given stay as they are. An existing thread needs `base_rev`, the `rev` from the last `resume` or `checkpoint`. Returns the new `rev`. `excerpt` is what the user themselves said in this session that may matter across topics (not the whole conversation); it is used once for memory extraction and never stored. The reply's `extraction` is `done` with new entry `ids`, `skipped` or `failed` with a `reason`; it never changes whether the checkpoint was saved."""
        slug = _slug(thread)
        patch = state_patch or {}
        _check_patch(patch)
        host = _one_line(host, "host")
        title = _one_line(title, "title") if title is not None else None
        if not patch and title is None and status is None:
            raise ToolError("nothing to save: give state_patch, title or status")
        with WRITE_LOCK:
            current = load(slug)
            if current is None:
                if base_rev is not None:
                    raise ToolError(f"thread does not exist: {slug}")
                front = {"thread": slug, "title": slug, "status": "active"}
                sections = dict.fromkeys(SECTIONS, "")
            else:
                text, front, sections = current
                if base_rev != _rev(text):
                    raise ToolError(f"base_rev does not match the current rev of {slug}: resume the thread first")
            if title:
                front["title"] = title
            if status:
                front["status"] = status
            front["updated"] = datetime.now().astimezone().isoformat(timespec="seconds")
            front["updated_by"] = host
            sections.update({name: content.strip() for name, content in patch.items()})
            content = _render(front, sections)

            def apply() -> None:
                target = thread_path(slug)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content.encode("utf-8"))

            commit_paths(config, host, "checkpoint", slug, [f"{THREADS_DIR}/{slug}.md"], apply)
            saved = {"thread": slug, "status": front["status"], "rev": _rev(content)}
        # After the write lock is released: the model call is slow and the checkpoint is already committed.
        return {**saved, "extraction": extract(config, slug, host, excerpt)}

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
                }
            )
        return sorted(found, key=lambda t: t["updated"], reverse=True)

    @mcp.tool()
    def threads(status: Status = "active") -> list[dict[str, str]]:
        """List thread files with the given status (default active): slug, title, status, last update time and the host that saved it."""
        return listing(status)

    @mcp.tool()
    def resume(thread: str | None = None) -> dict[str, Any]:
        """Get the saved progress of a thread and its `rev`. Without `thread`: the only active thread, or just a `candidates` list when several are active (ask the user which one), or an empty checkpoint when none is."""
        empty: dict[str, Any] = {"thread": None, "state": None, "rev": None, "candidates": []}
        if thread is None:
            active = listing("active")
            if len(active) != 1:
                return {**empty, "candidates": active}
            slug = active[0]["slug"]
        else:
            slug = _slug(thread)
        loaded = load(slug)
        if loaded is None:
            raise ToolError(f"no such thread: {slug}")
        text, front, sections = loaded
        return {
            "thread": {"slug": slug, "title": front.get("title", slug), "status": front.get("status", ""), "updated": front.get("updated", ""), "updated_by": front.get("updated_by", "")},
            "state": sections,
            "rev": _rev(text),
            "candidates": [],
        }
