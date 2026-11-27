"""The `patch` and `set_props` tools: partial edits of an existing note."""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core import contract
from ark_core.config import Config
from ark_core.history import commit_write
from ark_core.paths import PathGuardError


def _edit(
    config: Config,
    host: str,
    tool: str,
    path: str,
    transform: Callable[[str], str],
    expected_hash: str | None = None,
) -> None:
    """Run `transform` over an existing note's text and commit the result.

    The new text is computed in `check`, so a failed transform refuses the call before
    any snapshot or write happens. `expected_hash` is checked first and inside the write
    lock, so a concurrent edit is reported as a conflict rather than as a missing `find`.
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
        commit_write(config, host, tool, path, apply, check, expected_hash)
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


_BARE = re.compile(r"^\w[\w .\-/]*$")
_RESERVED = {"true", "false", "null", "yes", "no", "on", "off", "y", "n", "~"}
_KEY = re.compile(r"""^[^\s#:'"\[\]{}&*!|>%@`,-][^:\r\n]*$""")
_KEY_LINE = re.compile(r"^([^\s#:][^:]*?):(?:\s|$)")
_DATE_LIKE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}")  # a bare date would be read back as a date, not a string


def _yaml_value(value: object) -> str:
    """Render a value on one line: plain when unambiguous, else JSON (which is valid YAML)."""
    if isinstance(value, str) and _BARE.match(value) and not value.endswith(" ") and not _DATE_LIKE.match(value):
        try:
            float(value)
        except ValueError:
            if value.lower() not in _RESERVED:
                return value
    return json.dumps(value, ensure_ascii=False)


def set_frontmatter(text: str, props: dict[str, object], path: str) -> str:
    """Set top-level frontmatter keys; every other line, comment and the body stay as they are."""
    for key in props:
        if not _KEY.match(key) or key != key.rstrip():
            raise ToolError(f"not a usable property name: {key!r}")
    if text.startswith("﻿"):
        return "﻿" + set_frontmatter(text[1:], props, path)
    lines = text.splitlines(keepends=True)
    eol = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    if not lines or lines[0].rstrip("\r\n") != "---":
        block = "".join(f"{k}: {_yaml_value(v)}{eol}" for k, v in props.items())
        return f"---{eol}{block}---{eol}{text}"
    close = next((i for i in range(1, len(lines)) if lines[i].rstrip("\r\n") == "---"), None)
    if close is None:
        raise ToolError(f"frontmatter in {path} is not closed with ---")
    for key, value in props.items():
        new = f"{key}: {_yaml_value(value)}{eol}"
        start = next(
            (i for i in range(1, close) if (m := _KEY_LINE.match(lines[i])) and m[1] == key), None
        )
        if start is None:
            lines[close:close] = [new]
            close += 1
            continue
        end = start + 1
        while end < close and (
            lines[end][:1] in " \t\r\n" or lines[end].startswith("-")
        ):
            end += 1
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        lines[start:end] = [new]
        close -= (end - start) - 1
    return "".join(lines)


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool(meta=contract.contract(contract.VAULT_WRITE, contract.CORE))
    def patch(
        path: str,
        find: str | None = None,
        replace: str | None = None,
        heading: str | None = None,
        content: str | None = None,
        expected_hash: str | None = None,
        host: str = "unknown",
    ) -> str:
        """Edit part of a note, in one of two forms. One git commit per call.

        `find` + `replace`: replace the one occurrence of `find`.
        `heading` + `content`: replace the content under a heading (give it as `Title` or
        `## Title` to pick a level); its subsections are kept.

        Pass the `content_hash` from your last `read` as `expected_hash` to be refused with
        `VAULT_CONTENT_CONFLICT` instead of editing a note that changed in between; a stale
        hash is reported as a conflict, not as a missing `find`.

        Use this rather than `write` whenever the note keeps anything you are not rewriting.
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
            old, new = find, replace
            if "\r\n" in text and "\r\n" not in old:
                # Callers send "\n"; match and write the note's own line endings.
                old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
            count = text.count(old)
            if count == 0:
                raise ToolError(
                    f"find text not found in {path}. Read the note (or the part of it) and pass text "
                    f"copied from the file exactly; a heading edit needs `heading` + `content` instead."
                )
            if count > 1:
                raise ToolError(
                    f"find text matches {count} times in {path}; make it unique by including "
                    f"surrounding lines, or use `heading` + `content` to replace a whole section."
                )
            return text.replace(old, new)

        _edit(config, host, "patch", path, transform, expected_hash)
        return f"patched {path}"

    @mcp.tool(meta=contract.contract(contract.VAULT_WRITE, contract.CORE))
    def set_props(
        path: str, props: dict[str, Any], expected_hash: str | None = None, host: str = "unknown"
    ) -> str:
        """Set frontmatter properties of a note; other fields and the body are kept. One git commit per call.

        Pass the `content_hash` from your last `read` as `expected_hash` to be refused with
        `VAULT_CONTENT_CONFLICT` instead of setting properties on a note that changed in between.
        """
        if not props:
            raise ToolError("props must not be empty")
        _edit(config, host, "set_props", path, lambda text: set_frontmatter(text, props, path), expected_hash)
        return f"updated properties of {path}"
