"""The `patch` and `set_props` tools: partial edits of an existing note."""

import re
from collections.abc import Callable
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core.config import Config
from ark_core.history import commit_write
from ark_core.paths import PathGuardError


def _edit(config: Config, host: str, tool: str, path: str, transform: Callable[[str], str]) -> None:
    """Run `transform` over an existing note's text and commit the result.

    The new text is computed in `check`, so a failed transform refuses the call before
    any snapshot or write happens.
    """
    new_text = ""

    def check(target: Path) -> None:
        nonlocal new_text
        if not target.is_file():
            raise ToolError(f"note not found: {path}")
        with target.open(encoding="utf-8", newline="") as f:
            old_text = f.read()
        new_text = transform(old_text)
        if new_text == old_text:
            raise ToolError(f"nothing to change in {path}")

    def apply(target: Path) -> None:
        with target.open("w", encoding="utf-8", newline="") as f:
            f.write(new_text)

    try:
        commit_write(config, host, tool, path, apply, check)
    except PathGuardError as e:
        raise ToolError(str(e)) from e


_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")


def _headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """(line index, level, title) of every ATX heading outside code fences."""
    found, fence = [], False
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence and (m := _HEADING.match(line.rstrip("\r\n"))):
            found.append((i, len(m[1]), m[2]))
    return found


def replace_section(text: str, heading: str, content: str, path: str) -> str:
    """Replace the content under `heading` (up to the next heading of any level)."""
    want = _HEADING.match(heading.strip())
    level, title = (len(want[1]), want[2]) if want else (None, heading.strip())
    lines = text.splitlines(keepends=True)
    all_headings = _headings(lines)
    hits = [h for h in all_headings if h[2] == title and level in (None, h[1])]
    if not hits:
        raise ToolError(f"heading not found in {path}: {heading}")
    if len(hits) > 1:
        raise ToolError(f"heading matches {len(hits)} times in {path}: {heading}; include its # level")
    start = hits[0][0]
    end = next((i for i, _, _ in all_headings if i > start), len(lines))
    eol = "\r\n" if "\r\n" in text else "\n"
    body = content.replace("\r\n", "\n").strip("\n").replace("\n", eol)
    new_body = f"{eol}{body}{eol}" if body else ""
    if end < len(lines):
        new_body += eol
    heading_line = lines[start].rstrip("\r\n") + eol
    return "".join(lines[:start]) + heading_line + new_body + "".join(lines[end:])


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool()
    def patch(
        path: str,
        find: str | None = None,
        replace: str | None = None,
        heading: str | None = None,
        content: str | None = None,
        host: str = "unknown",
    ) -> str:
        """Edit part of a note, in one of two forms. One git commit per call.

        `find` + `replace`: replace the one occurrence of `find`.
        `heading` + `content`: replace the content under a heading (give it as `Title` or
        `## Title` to pick a level); its subsections are kept.
        """
        by_text = find is not None and replace is not None
        by_heading = heading is not None and content is not None
        if by_text == by_heading or (find, replace, heading, content).count(None) != 2:
            raise ToolError("give either find + replace, or heading + content")

        def transform(text: str) -> str:
            if by_heading:
                return replace_section(text, heading, content, path)
            if not find:
                raise ToolError("find must not be empty")
            count = text.count(find)
            if count == 0:
                raise ToolError(f"find text not found in {path}")
            if count > 1:
                raise ToolError(f"find text matches {count} times in {path}; make it unique")
            return text.replace(find, replace)

        _edit(config, host, "patch", path, transform)
        return f"patched {path}"
