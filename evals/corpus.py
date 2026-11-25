"""Read-only profile of a vault's corpus: how many notes, how long, how tagged, how linked.

Every threshold the agent plan sets (resident budget, fold window, single-step cap, how many
neighbours to attach) is supposed to come from the measured shape of a real vault instead of
a guess. This is the measuring instrument: it walks the notes, reports per-note size
percentiles, the tag distribution and the one-hop link degree distribution, and writes
nothing — no index, no database, no git state.

    python evals/corpus.py --vault E:\\path\\to\\vault
    python evals/corpus.py --vault <vault> --out corpus.json

Stdlib only, like the rest of ``evals/``: it has to run on a laptop without the workspace
installed, and it must never be the reason a read-only look at a live vault fails.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fingerprint  # noqa: E402

#: Tags written inline in the body, e.g. ``#项目``. Mirrors the rule the search index uses.
INLINE_TAG = re.compile(r"(?:^|\s)#([\w/-]+)")
#: ``[[target]]`` / ``[[target|alias]]`` / ``![[target#section]]``.
WIKILINK = re.compile(r"!?\[\[([^\]|#\\\n]*)(?:#[^\]|\\\n]*)?(?:\\?\|[^\]\n]*)?\]\]")
#: ``[text](path.md)``; scheme-bearing urls are not vault links.
MARKDOWN_LINK = re.compile(r"!?\[(?:[^\[\]\n]|\[[^\[\]\n]*\])*\]\((<[^>\n]*>|(?:[^()\s]|\([^()\s]*\))*)\)")
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:|//|^#")


def percentile(values: list[float], p: float) -> float:
    """The p-th percentile of ``values`` by linear interpolation between closest ranks.

    Interpolating matters here: a vault has tens of notes, not thousands, so the 90th
    percentile of a handful must be read as "between these two notes", not rounded onto
    whichever note happened to sort next to it.
    """
    if not values:
        return 0
    ordered = sorted(values)
    position = (len(ordered) - 1) * p / 100
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    weight = position - low
    return ordered[low] + (ordered[high] - ordered[low]) * weight


def _distribution(values: list[float]) -> dict:
    return {
        "p50": percentile(values, 50),
        "p90": percentile(values, 90),
        "p99": percentile(values, 99),
        "max": max(values) if values else 0,
        "total": sum(values),
    }


def note_paths(vault: Path) -> list[str]:
    """Vault-relative posix paths of every note the search index would see.

    Hidden directories and the root-level ``ark/`` state folder are not corpus: they are
    Ark's own bookkeeping (threads, memory, traces), and counting them would inflate every
    size threshold with material no query ever retrieves.
    """
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(vault):
        at_root = Path(dirpath) == vault
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and not (at_root and d == "ark"))
        rel_dir = Path(dirpath).relative_to(vault)
        found += [(rel_dir / name).as_posix() for name in sorted(filenames) if name.endswith(".md")]
    return sorted(found)


def frontmatter_tags(text: str) -> tuple[list[str], str]:
    """Tags from the frontmatter ``tags:`` property (inline or block list), and the body.

    ``tags:[a, b]``, ``tags: a b``, and a block list of ``- item`` lines are all the forms
    the search index honours, so they are all counted here.
    """
    if not (text.startswith("---\n") and (end := text.find("\n---", 4)) != -1):
        return [], text
    found: list[str] = []
    block = False
    for line in text[4:end].splitlines():
        if line.startswith("tags:"):
            value = line[5:].strip().strip("[]")
            found += [tag for tag in re.split(r"[,\s]+", value) if tag]
            block = not value
        elif block and line.lstrip().startswith("- "):
            found.append(line.lstrip()[2:].strip())
        elif not line.startswith((" ", "\t")):
            block = False
    return found, text[end + 4 :]


def link_targets(text: str) -> list[str]:
    """Link targets written in one note, in document order, wikilinks and markdown alike."""
    targets = [match.group(1).strip() for match in WIKILINK.finditer(text)]
    for match in MARKDOWN_LINK.finditer(text):
        url = match.group(1).strip()
        if not _SCHEME.match(url):
            targets.append(url.strip("<>"))
    return [target for target in targets if target]


def _normalise(target: str) -> str:
    return target.strip().removesuffix(".md").strip("/")


def resolve(target: str, notes: set[str]) -> str | None:
    """The note a link target points at, or None.

    Same rule as the ``links`` tool: an exact vault-relative path wins, otherwise a note
    whose path ends with ``/<target>``. Ambiguity is resolved the way the vault reads
    (shortest path, then alphabetical) so a profile of the same vault always agrees with
    itself.
    """
    wanted = _normalise(target)
    if not wanted:
        return None
    bare = {note.removesuffix(".md"): note for note in notes}
    if wanted in bare:
        return bare[wanted]
    matches = sorted(note for note in notes if _normalise(note).endswith("/" + wanted))
    return matches[0] if matches else None


def profile(vault: Path) -> dict:
    """Measure one vault. Pure read: nothing under ``vault`` is created or modified."""
    vault = Path(vault).resolve()
    paths = note_paths(vault)
    texts: dict[str, str] = {}
    for rel in paths:
        try:
            texts[rel] = (vault / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    notes = set(texts)
    chars = sorted(len(text) for text in texts.values())
    lines = sorted(len(text.splitlines()) for text in texts.values())

    tag_counts: dict[str, int] = {}
    notes_with_tags = 0
    for text in texts.values():
        found, body = frontmatter_tags(text)
        tags = {tag.strip().lstrip("#").lower() for tag in found if tag.strip()}
        tags |= {tag.lower() for tag in INLINE_TAG.findall(body) if not tag.isdigit()}
        if tags:
            notes_with_tags += 1
        for tag in tags:
            tag_counts[tag] = tag_counts.get(tag, 0) + 1

    outgoing = dict.fromkeys(notes, 0)
    incoming = dict.fromkeys(notes, 0)
    dangling: set[tuple[str, str]] = set()
    for rel, text in texts.items():
        for target in link_targets(text):
            resolved = resolve(target, notes)
            if resolved is None:
                dangling.add((rel, _normalise(target)))
                continue
            outgoing[rel] += 1
            if resolved != rel:
                incoming[resolved] += 1

    out_degrees = sorted(outgoing.values())
    in_degrees = sorted(incoming.values())
    version = hashlib.sha256(
        "\n".join(f"{rel}\0{hashlib.sha256(text.encode()).hexdigest()}" for rel, text in sorted(texts.items())).encode()
    ).hexdigest()
    return {
        "run": fingerprint.run_fingerprint(corpus=version),
        "dataset": {"path": vault.as_posix(), "notes": len(texts), "version": version},
        "notes": len(texts),
        "total_chars": sum(chars),
        "total_lines": sum(lines),
        "chars": _distribution(chars),
        "lines": _distribution(lines),
        "tags": {
            "notes_with_tags": notes_with_tags,
            "distinct": len(tag_counts),
            "counts": dict(sorted(tag_counts.items())),
        },
        "links": {
            "notes": [
                {"path": rel, "outgoing": outgoing[rel], "incoming": incoming[rel]} for rel in sorted(notes)
            ],
            "with_outgoing": sum(1 for value in out_degrees if value),
            "orphans": sum(1 for rel in notes if not outgoing[rel] and not incoming[rel]),
            "out_degree": _distribution(out_degrees),
            "in_degree": _distribution(in_degrees),
            "dangling_targets": len(dangling),
        },
    }


def summary(measured: dict) -> str:
    """The few lines a human reads before deciding a threshold."""
    lines = [
        f"vault: {measured['dataset']['path']}",
        f"notes: {measured['notes']}  chars: {measured['total_chars']}  lines: {measured['total_lines']}",
        f"chars  P50 {measured['chars']['p50']:.0f}  P90 {measured['chars']['p90']:.0f}  "
        f"P99 {measured['chars']['p99']:.0f}  max {measured['chars']['max']}",
        f"lines  P50 {measured['lines']['p50']:.0f}  P90 {measured['lines']['p90']:.0f}  "
        f"P99 {measured['lines']['p99']:.0f}  max {measured['lines']['max']}",
        f"tags   {measured['tags']['distinct']} distinct on {measured['tags']['notes_with_tags']} note(s)",
        f"links  {measured['links']['with_outgoing']} note(s) with outgoing, "
        f"{measured['links']['orphans']} orphan(s), {measured['links']['dangling_targets']} dangling target(s)",
        f"out    P50 {measured['links']['out_degree']['p50']:.0f}  P90 {measured['links']['out_degree']['p90']:.0f}",
        f"in     P50 {measured['links']['in_degree']['p50']:.0f}  P90 {measured['links']['in_degree']['p90']:.0f}",
        f"corpus version: {measured['dataset']['version'][:12]}",
    ]
    if measured["tags"]["counts"]:
        top = sorted(measured["tags"]["counts"].items(), key=lambda item: (-item[1], item[0]))[:10]
        lines.append("top tags: " + ", ".join(f"{tag}({count})" for tag, count in top))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only corpus profile of an Ark vault")
    parser.add_argument("--vault", type=Path, required=True, help="the vault to measure (read only)")
    parser.add_argument("--out", type=Path, default=None, help="write the profile here as JSON")
    args = parser.parse_args(argv)

    vault = args.vault
    if not vault.is_dir() or not (vault / "ark.toml").is_file():
        print(f"corpus: {vault} is not an Ark vault (no ark.toml there)", file=sys.stderr)
        return 2

    measured = profile(vault)
    print(summary(measured))
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(measured, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"-> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
