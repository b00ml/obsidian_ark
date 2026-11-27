"""The `patch`, `set_props` and `outline` tools: partial edits, and the shape of a note."""

import json
import re
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, NotRequired, TypedDict

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core import contract
from ark_core.config import Config
from ark_core.history import commit_write, content_hash
from ark_core.paths import PathGuardError, resolve_in_vault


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


class Edit(TypedDict):
    """One item of `patch`'s `edits` batch: locate `find`, put `replace` there instead."""

    find: str
    replace: str
    near_line: NotRequired[int]  # 1-based line to disambiguate a `find` that occurs more than once


def _headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """(line index, level, title) of every ATX heading outside code fences."""
    found, fence = [], False
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence and (m := _HEADING.match(line.rstrip("\r\n"))):
            found.append((i, len(m[1]), m[2]))
    return found


_FRONT_KEY = re.compile(r"^([^\s#:][^:]*?):(?:[ \t]+(.*))?$")
#: A frontmatter value that is not a plain string: a collection, a block scalar, an anchor, or a
#: YAML null. Those are reported as "no summary" rather than as their literal source text.
_NOT_A_STRING = ("[", "{", "|", ">", "&", "*", "-", "!", "%", "@", "`")
_NULLISH = {"", "~", "null", "Null", "NULL"}


def _frontmatter(lines: list[str]) -> tuple[list[str], str | None]:
    """(top-level keys in document order, the string `summary` or None).

    A block that is not closed is reported as "no frontmatter" instead of an error: a note whose
    header is broken still has a heading tree worth navigating, and refusing to describe it would
    leave the caller with nothing to act on.
    """
    if not lines or lines[0].lstrip("\ufeff").rstrip("\r\n") != "---":
        return [], None
    close = next((i for i in range(1, len(lines)) if lines[i].rstrip("\r\n") == "---"), None)
    if close is None:
        return [], None
    keys: dict[str, None] = {}
    summary: str | None = None
    for line in lines[1:close]:
        match = _FRONT_KEY.match(line.rstrip("\r\n"))
        if not match:
            continue  # a nested item, a comment, or a continuation line
        key, value = match[1], (match[2] or "").strip()
        keys.setdefault(key, None)
        if key != "summary" or value in _NULLISH or value.startswith(_NOT_A_STRING):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        summary = value
    return list(keys), summary


def _sections(lines: list[str]) -> list[dict[str, Any]]:
    """Every ATX heading with the 1-based range of its section, outside code fences.

    A section runs to the line before the next heading of the same or a higher level, or to the
    end of the note: that is the range `read(range=...)` needs to see the whole section, its
    subsections included.
    """
    found: list[dict[str, Any]] = []
    all_headings = _headings(lines)
    for position, (index, level, title) in enumerate(all_headings):
        end = len(lines)
        for later_index, later_level, _ in all_headings[position + 1 :]:
            if later_level <= level:
                end = later_index
                break
        found.append(
            {
                "level": level,
                "title": title,
                "start_line": index + 1,
                "end_line": end,
                "char_count": len("".join(lines[index:end])),
            }
        )
    return found


def _closest_headings(text: str, wanted: str, limit: int = 3) -> str:
    """A self-heal hint for a miss: the `limit` headings whose title is closest to `wanted`.

    A near miss is almost always a nearby section, so the caller's next step is one `read` of a
    named range rather than a whole re-read. Closeness is the shared text between the two titles,
    so `风险与对策` offers `风险` before an unrelated heading. A note with no headings yields an
    empty string: an empty hint block would be noise, not help.
    """
    sections = _sections(text.splitlines(keepends=True))
    if not sections:
        return ""
    want = wanted.strip().lstrip("#").strip()

    def closeness(section: dict[str, Any]) -> tuple[float, int]:
        ratio = SequenceMatcher(None, want, str(section["title"])).ratio()
        # The nearer line range breaks ties, so the order is deterministic.
        return (ratio, -int(section["start_line"]))

    lines = ["", "The closest headings in this note:"]
    for section in sorted(sections, key=closeness, reverse=True)[:limit]:
        lines.append(f"- `{section['title']}` [{section['start_line']}, {section['end_line']}]")
    lines.append("Read one with `read(range=[start, end])`, or pass it to `heading` + `content`.")
    return "\n".join(lines)


def replace_section(text: str, heading: str, content: str, path: str) -> str:
    """Replace the content under `heading` (up to the next heading of any level)."""
    want = _HEADING.match(heading.strip())
    level, title = (len(want[1]), want[2]) if want else (None, heading.strip())
    lines = text.splitlines(keepends=True)
    all_headings = _headings(lines)
    hits = [h for h in all_headings if h[2] == title and level in (None, h[1])]
    if not hits:
        raise ToolError(f"heading not found in {path}: {heading}" + _closest_headings(text, title))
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


def _line_starts(text: str) -> list[int]:
    """The character offset at which each 1-based line starts, plus the end offset."""
    starts, at = [0], 0
    for line in text.splitlines(keepends=True):
        at += len(line)
        starts.append(at)
    return starts


def _line_of(starts: list[int], offset: int) -> int:
    """The 1-based line that `offset` falls on."""
    line = 1
    for index, start in enumerate(starts):
        if start > offset:
            break
        line = index + 1
    return line


def _located(text: str, edit: Edit, position: int, path: str, starts: list[int]) -> tuple[int, int, str]:
    """(start, end, replacement) for one edit, located against `text` alone.

    Every edit is resolved against the same original text, so one edit's replacement can never
    shift where a later one looks: the offsets are computed first and the text is rewritten once.
    """
    find, near = edit.get("find"), edit.get("near_line")
    replace = edit.get("replace") or ""
    if not find:
        raise ToolError(
            f"edits[{position}].find must not be empty: it is the text to look for, and an empty "
            f"string matches everywhere. Give the exact text to replace, or use `heading` + `content`."
        )
    old, new = find, replace
    if "\r\n" in text and "\r\n" not in old:
        # Callers send "\n"; match and write the note's own line endings.
        old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
    offsets: list[int] = []
    at = text.find(old)
    while at != -1:
        offsets.append(at)
        at = text.find(old, at + 1)
    if not offsets:
        raise ToolError(
            f"edits[{position}].find text not found in {path}. Read the note (or the part of it) and "
            f"pass text copied from the file exactly." + _closest_headings(text, find)
        )
    start = offsets[0]
    if len(offsets) > 1:
        if near is None:
            raise ToolError(
                f"edits[{position}].find text matches {len(offsets)} times in {path}; pass "
                f"`near_line` (the 1-based line it is on) or include surrounding lines to make it unique."
            )
        line_of = [(_line_of(starts, offset), offset) for offset in offsets]
        distance = [abs(line - near) for line, _ in line_of]
        closest = min(distance)
        winners = [offset for (line, offset), span in zip(line_of, distance) if span == closest]
        if len(winners) > 1:
            lines = ", ".join(str(line) for line, _ in line_of if abs(line - near) == closest)
            raise ToolError(
                f"edits[{position}].find text has two equally near matches at lines {lines} in {path} "
                f"for near_line {near}; include surrounding lines to make it unique."
            )
        start = winners[0]
    return start, start + len(old), new


def apply_edits(text: str, edits: list[Edit], path: str) -> str:
    """Rewrite `text` with a batch of edits, or refuse the whole batch.

    All offsets are located against the same original `text` and applied in one pass, so a batch
    is atomic by construction: a refused edit, a tie or an overlap raises before any text is
    produced, and the caller never sees a half-edited note.
    """
    starts = _line_starts(text)
    spans = [_located(text, edit, position, path, starts) for position, edit in enumerate(edits)]
    order = sorted(range(len(spans)), key=lambda index: spans[index][0])
    for left, right in zip(order, order[1:]):
        if spans[right][0] < spans[left][1]:
            raise ToolError(
                f"edits[{right}] and edits[{left}] replace overlapping text in {path}: merge them into "
                f"one edit whose `find` covers both, so the batch has one unambiguous result."
            )
    pieces, cursor = [], 0
    for index in order:
        start, end, new = spans[index]
        pieces.append(text[cursor:start])
        pieces.append(new)
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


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
        edits: list[Edit] | None = None,
        expected_hash: str | None = None,
        host: str = "unknown",
    ) -> str:
        """Edit part of a note, in one of three forms. One git commit per call.

        `find` + `replace`: replace the one occurrence of `find`.
        `heading` + `content`: replace the content under a heading (give it as `Title` or
        `## Title` to pick a level); its subsections are kept.
        `edits`: a list of `{find, replace, near_line?}` applied together, all located in the same
        original text; `near_line` (1-based) picks the occurrence nearest that line when `find`
        occurs more than once, and a tie is refused. An overlap, an empty `find`, a miss or an
        unresolvable repeat refuses the whole batch: nothing is written and no snapshot is made.

        Pass the `content_hash` from your last `read` as `expected_hash` to be refused with
        `VAULT_CONTENT_CONFLICT` instead of editing a note that changed in between; a stale
        hash is reported as a conflict, not as a missing `find`.

        Use this rather than `write` whenever the note keeps anything you are not rewriting.
        """
        by_text = find is not None and replace is not None
        by_heading = heading is not None and content is not None
        by_edits = edits is not None
        # The two single-change forms each use exactly two of the four slots; `edits` uses none.
        untouched = 4 if by_edits else 2
        if sum((by_text, by_heading, by_edits)) != 1 or (find, replace, heading, content).count(None) != untouched:
            raise ToolError(
                "give exactly one form: find + replace, or heading + content, or edits "
                "([{find, replace, near_line?}, ...])"
            )
        if by_edits and not edits:
            raise ToolError(
                "edits must not be empty: pass at least one {find, replace} item, or use find + replace "
                "for a single change"
            )

        def transform(text: str) -> str:
            if by_edits:
                return apply_edits(text, edits, path)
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
                    + _closest_headings(text, find)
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

    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def outline(path: str) -> str:
        """The shape of a note without reading it: line count, content hash, frontmatter keys, and
        every heading with the 1-based line range of its section.

        Take one of those ranges to `read(range=...)` to see just that section. `content_hash` is
        the same hash `read` puts in `_meta`; pass it as `expected_hash` to a write to have that
        write refused if the note changes in between.
        """
        try:
            target = resolve_in_vault(config.vault, path)
            with target.open(encoding="utf-8", newline="") as f:
                text = f.read()
        except PathGuardError as e:
            raise ToolError(str(e)) from e
        except FileNotFoundError as e:
            raise ToolError(f"note not found: {path}") from e
        rel = target.relative_to(config.vault.resolve()).as_posix()
        lines = text.splitlines(keepends=True)
        keys, summary = _frontmatter(lines)
        return json.dumps(
            {
                "path": path,
                "total_lines": len(lines),
                "content_hash": content_hash(config.vault, rel),
                "frontmatter_keys": keys,
                "summary": summary,
                "headings": _sections(lines),
            },
            ensure_ascii=False,
        )
