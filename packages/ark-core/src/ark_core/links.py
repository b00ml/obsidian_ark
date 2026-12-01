"""The `links`, `move` and `delete` tools: outgoing links and backlinks of a note, moving a note
while keeping every link to it working, and deleting notes while re-pointing what referred to them.

Link forms understood: `[[wikilink]]` and `[text](markdown/link.md)`. Links inside
code fences and inline code are not links.
"""

import json
import os
import posixpath
import re
from pathlib import Path, PurePosixPath
from typing import NotRequired, TypedDict
from urllib.parse import quote, unquote

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core import annotations, contract, notes
from ark_core.config import Config
from ark_core.history import commit_paths
from ark_core.paths import PathGuardError, resolve_for_write, resolve_in_vault

_TOKEN = re.compile(
    r"""
    (?P<code>^[ ]{0,3}(?P<fence>`{3,}|~{3,}).*?(?:^[ ]{0,3}(?P=fence)[`~]*[ \t]*$|\Z)  # fenced block
        |`+[^`]+?`+)                                                                      # inline code
    |(?P<wiki>!?\[\[(?P<wtarget>[^\]|#\\\n]*)(?P<wfrag>\#[^\]|\\\n]*)?(?P<walias>\\?\|[^\]\n]*)?\]\])
    |(?P<md>!?\[(?:[^\[\]\n]|\[[^\[\]\n]*\])*\]\((?P<murl><[^>\n]*>|(?:[^()\s]|\([^()\s]*\))*)(?:\s+(?:"[^"\n]*"|'[^'\n]*'))?\s*\))
    """,
    re.VERBOSE | re.MULTILINE | re.DOTALL,
)


def list_notes(vault: Path) -> list[str]:
    """Vault-relative posix paths of every `.md` note, skipping hidden directories."""
    root = vault.resolve()
    notes = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        rel_dir = Path(dirpath).relative_to(root)
        notes += [
            (rel_dir / f).as_posix()
            for f in filenames
            if f.endswith(".md") and (Path(dirpath) / f).resolve().is_relative_to(root)
        ]
    return sorted(notes)


def read_text(vault: Path, rel: str) -> str:
    return (vault.resolve() / rel).read_bytes().decode("utf-8", errors="surrogateescape")


def _visible_notes(config: Config) -> tuple[list[str], set[str]]:
    """`(notes the AI may discover, those it may not)`, under the same valve the index applies.

    `links` walks the vault itself rather than reading the derived index, so it has to make the
    same two decisions `ark_core.notes` makes there: a `[core] ai_exclude` directory prefix, and a
    note whose own frontmatter says `ark_ai: false`. Reading the note is unavoidable for the
    second one, and the caller needs the excluded set anyway to filter its own results.
    """
    visible: list[str] = []
    excluded: set[str] = set()
    for path in list_notes(config.vault):
        if config.ai_exclude.matches(path):
            excluded.add(path)
            continue
        try:
            text = read_text(config.vault, path)
        except OSError:
            visible.append(path)  # unreadable now; the index keeps its last decision either way
            continue
        if notes.is_ai_excluded(notes.parse(text)[0]):
            excluded.add(path)
        else:
            visible.append(path)
    return visible, excluded


class Index:
    """The set of notes in the vault, able to resolve a link target to one of them."""

    def __init__(self, notes: list[str]):
        self.notes = set(notes)
        self._by_stem: dict[str, list[str]] = {}
        for note in notes:
            self._by_stem.setdefault(PurePosixPath(note).stem, []).append(note)

    def resolve_wikilink(self, source: str, target: str) -> str | None:
        """Note that `[[target]]` written in `source` points to, or None.

        `target` matches a note whose path, without `.md`, equals it or ends with
        `/<target>`. An exact vault-relative match wins; otherwise the match nearest
        to `source` (longest shared directory prefix, then shortest path, then
        alphabetical) is taken.
        """
        target = target.strip().removesuffix(".md").strip("/")
        if not target:
            return None
        if f"{target}.md" in self.notes:
            return f"{target}.md"
        stem = target.rsplit("/", 1)[-1]
        suffix = f"/{target}.md"
        candidates = [n for n in self._by_stem.get(stem, []) if n.endswith(suffix)]
        if not candidates:
            return None
        source_dir = PurePosixPath(source).parent.parts
        return min(candidates, key=lambda n: (-_shared_prefix(source_dir, PurePosixPath(n).parent.parts), len(n), n))

    def resolve_markdown(self, source: str, url: str) -> str | None:
        """Note that `[text](url)` written in `source` points to, or None.

        `url` is relative to the directory of `source` (a leading `/` means the vault
        root); `#fragment`, `?query`, `<...>` wrapping and percent-encoding are
        understood, and `.md` may be omitted. External URLs and links leaving the
        vault resolve to None.
        """
        url = url.strip().removeprefix("<").removesuffix(">")
        path = re.split(r"[#?]", url, maxsplit=1)[0]
        if not path or _SCHEME.match(path):
            return None
        path = unquote(path)
        parent = "" if path.startswith("/") else str(PurePosixPath(source).parent)
        full = posixpath.normpath(posixpath.join(parent, path.lstrip("/")))
        if full == ".." or full.startswith("../"):
            return None
        return next((c for c in (full, f"{full}.md") if c in self.notes), None)


_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:|//")


def _shared_prefix(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    count = 0
    for x, y in zip(a, b):
        if x != y:
            break
        count += 1
    return count


def _resolve(index: Index, source: str, match: re.Match) -> str | None:
    """The note a regex match links to, or None when it is code or links nowhere."""
    if match["wiki"]:
        return index.resolve_wikilink(source, match["wtarget"])
    return index.resolve_markdown(source, match["murl"]) if match["md"] else None


def outgoing(index: Index, source: str, text: str) -> set[str]:
    targets = (_resolve(index, source, m) for m in _TOKEN.finditer(text))
    return {t for t in targets if t}


def _wikilink_target(index: Index, source: str, old_target: str, src: str, dst: str) -> str:
    """The text for `[[old_target]]` after `src` became `dst`, written in the same style.

    A basename stays a basename, a partial path keeps as many folders as it had, a
    full path stays a full path, `.md` is kept or left out as before. When that short
    form no longer resolves to `dst` from `source`, more folders are added.
    """
    target = old_target.strip()
    has_md = target.endswith(".md")
    bare = target.removesuffix(".md").strip("/")
    parts = dst.removesuffix(".md").split("/")
    full = bare == src.removesuffix(".md")
    first = len(parts) if full else min(bare.count("/") + 1, len(parts))
    for count in range(first, len(parts) + 1):
        candidate = "/".join(parts[-count:]) + (".md" if has_md else "")
        if index.resolve_wikilink(source, candidate) == dst:
            return candidate
    return "/".join(parts) + (".md" if has_md else "")


def _markdown_url(new_source: str, old_url: str, dst: str) -> str:
    """The url of `[text](old_url)` after its target became `dst`, in the same style:
    vault-absolute or relative (with or without `./`), `.md` kept or left out,
    percent-encoded or not, `<...>` wrapping, `#fragment` and `?query` kept."""
    wrapped = old_url.startswith("<")
    inner = old_url[1:-1] if wrapped else old_url
    cut = re.search(r"[#?]", inner)
    path, tail = (inner[: cut.start()], inner[cut.start() :]) if cut else (inner, "")
    target = dst if unquote(path).endswith(".md") else dst.removesuffix(".md")
    if path.startswith("/"):
        new = "/" + target
    else:
        parent = posixpath.dirname(new_source)
        new = posixpath.relpath("/" + target, "/" + parent)
        if path.startswith("./") and not new.startswith("."):
            new = "./" + new
    if "%" in path:
        new = quote(new, safe="/")
    elif " " in new and not wrapped:
        new = new.replace(" ", "%20")
    new += tail
    return f"<{new}>" if wrapped else new


def rewrite_links(old: Index, new: Index, source: str, text: str, src: str, dst: str) -> str:
    """`text` of note `source` with its links to `src` (or, when `source` is `src`, all
    links its move would break) re-pointed at `dst`. Links that still resolve to the
    same note after the move are not touched."""
    return _rewrite(old, new, source, text, {src: dst}, follow_source=source == src)


def rewrite_links_to_replacements(
    old: Index, new: Index, source: str, text: str, replacements: dict[str, str]
) -> str:
    """`text` of `source` with each link to a note in `replacements` re-pointed at that note's
    replacement: `delete`'s batch form of `rewrite_links`, sharing its rules by construction.

    `new` is the vault as it will be once the deleted notes are gone. A replacement may itself be
    the note the link is written in: that is a link to a deleted note written *by* the note
    absorbing it, and it is re-pointed like any other — the absorbing note ends up referring to
    itself, which is what "every link to the deleted note now points at its replacement" means,
    and is the only outcome that leaves no link pointing at a path that no longer exists.
    """
    return _rewrite(old, new, source, text, replacements, follow_source=False)


def _rewrite(
    old: Index, new: Index, source: str, text: str, moves: dict[str, str], *, follow_source: bool
) -> str:
    """The one link rewriter behind `move` and `delete`.

    `moves` maps each note that stops existing at its old path to where its links should land.
    `follow_source` also fixes the links *of* the note being moved (the case `move` has and
    `delete` does not): that note is judged as if it already lived at its new path, so a link
    written beside it that still resolves after the move is left alone. Every style rule lives
    here, so a link `delete` re-points is formatted exactly as `move` would.
    """
    new_source = moves.get(source, source) if follow_source else source
    pieces, last = [], 0
    for m in _TOKEN.finditer(text):
        target = _resolve(old, source, m)
        if target is None or (target not in moves and not follow_source):
            continue
        dst = moves.get(target, target)
        if _resolve(new, new_source, m) == dst:
            continue
        if m["wiki"]:
            span, old_text = m.span("wtarget"), m["wtarget"]
            replacement = _wikilink_target(new, new_source, old_text, target, dst)
            lead, trail = old_text[: len(old_text) - len(old_text.lstrip())], old_text[len(old_text.rstrip()) :]
            replacement = lead + replacement + trail
        else:
            span = m.span("murl")
            replacement = _markdown_url(new_source, m["murl"], dst)
        pieces += [text[last : span[0]], replacement]
        last = span[1]
    return "".join(pieces) + text[last:]


class Deletion(TypedDict):
    """One note to delete, and optionally the note that absorbs what linked to it."""

    path: str
    replacement: NotRequired[str]


class _Planned(TypedDict):
    """One resolved deletion: the note to remove and where its inbound links should land."""

    path: str
    replacement: str | None


def register(mcp: MCPServer, config: Config) -> None:
    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def links(path: str) -> str:
        """Outgoing links and backlinks of a note, as JSON `{"outgoing": [...], "backlinks": [...]}` of vault-relative paths."""
        try:
            resolve_in_vault(config.vault, path)
        except PathGuardError as e:
            raise ToolError(str(e)) from e
        rel = resolve_in_vault(config.vault, path).relative_to(config.vault.resolve()).as_posix()
        all_notes = list_notes(config.vault)
        if rel not in all_notes:
            raise ToolError(f"note not found: {path}")
        # The note the caller named explicitly is always readable, the same way `read` and
        # `outline` open a private note by path. Its *neighbours* are a different question: a
        # private note is not one, so neither the links it holds nor the links pointing at it may
        # be reported, or the graph would leak exactly the paths and titles `search` hides.
        neighbours, excluded = _visible_notes(config)
        index = Index(neighbours)
        result_out = sorted(t for t in outgoing(index, rel, read_text(config.vault, rel)) if t not in excluded)
        backlinks = sorted(
            n for n in neighbours
            if n not in excluded and rel in outgoing(index, n, read_text(config.vault, n))
        )
        return json.dumps({"outgoing": result_out, "backlinks": backlinks}, ensure_ascii=False)


    @mcp.tool(meta=contract.contract(contract.VAULT_WRITE, contract.CORE))
    def move(src: str, dst: str, host: str = "unknown") -> str:
        """Move or rename a note and re-point every link to it. One git commit, so one undo restores everything.

        The note's review annotations move with it, in the same commit: an undo puts the note,
        its backlinks and its annotations back together.
        """
        try:
            src_path = resolve_for_write(config.vault, src, config.readonly)
            dst_path = resolve_for_write(config.vault, dst, config.readonly)
        except PathGuardError as e:
            raise ToolError(str(e)) from e
        root = config.vault.resolve()
        src_rel, dst_rel = src_path.relative_to(root).as_posix(), dst_path.relative_to(root).as_posix()
        if not src_rel.endswith(".md") or not dst_rel.endswith(".md"):
            raise ToolError("move only handles .md notes")
        if not src_path.is_file():
            raise ToolError(f"note not found: {src}")
        if dst_path.exists():
            raise ToolError(f"destination already exists: {dst}")

        notes = list_notes(config.vault)
        old = Index(notes)
        new = Index(sorted((set(notes) - {src_rel}) | {dst_rel}))
        rewritten: dict[str, str] = {}
        readonly_skipped: list[str] = []
        for note in notes:
            text = read_text(config.vault, note)
            updated = rewrite_links(old, new, note, text, src_rel, dst_rel)
            if updated == text:
                continue
            try:
                resolve_for_write(config.vault, note, config.readonly)
            except PathGuardError:
                readonly_skipped.append(note)
                continue
            rewritten[note] = updated

        # The annotation file rides the same commit as the note and its backlinks (see `apply`).
        try:
            migration = annotations.plan_migration(config.vault, src_rel, dst_rel)
        except ValueError as e:
            raise ToolError(str(e)) from e

        def apply() -> None:
            # Move first: if it cannot happen, no backlink has been rewritten yet.
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            src_path.replace(dst_path)
            for note, text in rewritten.items():
                # The moved note's own links are rewritten too, and it now lives at dst.
                where = dst_path if note == src_rel else root / note
                where.write_bytes(text.encode("utf-8", errors="surrogateescape"))
            # The review record follows the note it reviews. Inside `apply` on purpose: the
            # annotation file joins this commit's file set, so one undo restores the note's
            # location, its backlinks *and* its annotations — never a half-migrated orphan.
            migration.apply(config.vault)

        commit_paths(
            config, host, "move", f"{src_rel} -> {dst_rel}",
            sorted({src_rel, dst_rel, *rewritten, *migration.touched}), apply,
        )
        summary = f"moved {src_rel} -> {dst_rel}; updated links in {len(rewritten)} notes"
        if migration.touched:
            summary += "; carried its annotations"
        if readonly_skipped:
            summary += f"; left unchanged, read-only: {', '.join(readonly_skipped)}"
        return summary

    @mcp.tool(meta=contract.contract(contract.VAULT_WRITE, contract.CORE))
    def delete(paths: list[Deletion], host: str = "unknown") -> str:
        """Delete one or more notes. One git commit covers every deletion and every link rewrite,
        so one undo restores every byte.

        Each item is `{"path": "笔记/碎片.md"}` and may carry `"replacement": "笔记/成熟.md"`,
        the note that absorbs it: every vault link pointing at the deleted note then points at its
        replacement instead, rewritten by the same rules `move` uses (wiki and markdown forms,
        aliases, `#fragment`s, code fences left alone). Without a replacement inbound links stay
        exactly as they are and the result names the notes that still point at the deleted one.

        The whole call is refused, with nothing deleted and no commit, if any path is missing, is
        not a `.md` note, sits under a readonly directory, or names one of the replacements.

        A deleted note's review annotations are deleted with it, in the same commit.
        """
        if not paths:
            raise ToolError("paths must not be empty: name at least one note to delete")
        root = config.vault.resolve()
        planned: list[_Planned] = []
        seen: set[str] = set()
        for item in paths:
            try:
                rel = resolve_for_write(config.vault, item["path"], config.readonly)
                replacement_rel = (
                    resolve_in_vault(config.vault, item["replacement"]).relative_to(root).as_posix()
                    if item.get("replacement") is not None
                    else None
                )
            except PathGuardError as e:
                raise ToolError(str(e)) from e
            rel = rel.relative_to(root).as_posix()
            if rel in seen:
                raise ToolError(f"the same note is listed twice: {item['path']}")
            seen.add(rel)
            if not (root / rel).is_file():
                raise ToolError(f"note not found: {item['path']}")
            planned.append({"path": rel, "replacement": replacement_rel})

        all_notes = list_notes(config.vault)
        existing = set(all_notes)
        for item in planned:
            replacement = item["replacement"]
            if replacement is None:
                continue
            if replacement in seen:
                raise ToolError(
                    f"replacement is itself being deleted: {replacement} (a note cannot absorb the "
                    f"links to it and be removed in the same call)"
                )
            if replacement not in existing:
                raise ToolError(f"replacement note not found: {replacement}")

        deleted = {item["path"] for item in planned}
        replacements = {item["path"]: item["replacement"] for item in planned if item["replacement"]}
        old = Index(all_notes)
        new = Index(sorted(existing - deleted))

        # Every note that survives is rewritten from its own bytes, through the same rules `move`
        # applies; a readonly note keeps its links and is reported below instead.
        rewritten: dict[str, str] = {}
        kept: dict[str, str] = {}
        for note in all_notes:
            if note in deleted:
                continue
            text = read_text(config.vault, note)
            kept[note] = text
            if not replacements:
                continue
            updated = rewrite_links_to_replacements(old, new, note, text, replacements)
            if updated == text:
                continue
            try:
                resolve_for_write(config.vault, note, config.readonly)
            except PathGuardError:
                continue  # a readonly note is never written; `stale` below reports it
            rewritten[note] = updated

        # Who still points at a deleted note once the rewrites above are applied. This is the
        # answer to "no replacement given" — and, with a replacement, the readonly notes that
        # could not be rewritten, so the caller is never told a lie about broken links.
        stale: list[str] = sorted(
            note
            for note, text in kept.items()
            if any(target in deleted for target in outgoing(old, note, rewritten.get(note, text)))
        )

        removals = [annotations.plan_removal(config.vault, note) for note in sorted(deleted)]

        def apply() -> None:
            # Notes first: if one cannot be removed, no link has been rewritten yet.
            for note in sorted(deleted):
                (root / note).unlink()
            for note, text in rewritten.items():
                (root / note).write_bytes(text.encode("utf-8", errors="surrogateescape"))
            # Each review record goes with the note it reviews, inside `apply` on purpose: it joins
            # this commit's file set, so one undo restores the note *and* its annotations.
            for removal in removals:
                removal.apply(config.vault)

        names = sorted(deleted)
        listed = ", ".join(names)
        label = listed if len(names) == 1 else f"{len(names)} notes: {listed}"
        commit_paths(
            config, host, "delete", label,
            sorted({*deleted, *rewritten, *(rel for removal in removals for rel in removal.touched)}), apply,
        )

        summary = f"deleted {label}"
        if rewritten:
            summary += f"; re-pointed incoming links in {len(rewritten)} notes: {', '.join(sorted(rewritten))}"
        if stale:
            summary += f"; still linked from: {', '.join(stale)}"
        noted = [rel for removal in removals for rel in removal.touched]
        if noted:
            summary += f"; deleted their annotations ({len(noted)})"
        return summary
