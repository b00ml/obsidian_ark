"""A `button` styled through a bare class loses to Obsidian's own button rule.

`app.css` ships `button:not(.clickable-icon)` with `height: var(--input-height)` (30px, off the
4px grid), plus a colour and `--text-color` declaration. A rule written as `.ark-thing { height:
28px }` has lower specificity, so the host wins and the control renders 30px — or keeps the
host's fill. The fix is always the same: restate the property on `button.ark-thing`.

`DESIGN.md` §4 says this in prose, and prose was not enough: during Spec 3a and Spec 3b the same
defect shipped three times (`.ark-btn` at 30px, `.ark-ctx-chip`, `.ark-filter-chip`), each caught
only by a hand-run Chromium measurement. This check makes it mechanical.

It reads the stylesheets the plugin actually ships and flags a bare-class rule that declares a
*cascade-sensitive* property on a class the source uses on a `<button>`. `height`, `min-height`,
`padding`, `background`, `background-color`, `border`, `color` and `box-shadow` are sensitive:
the host declares each of them, so a bare-class declaration is silently overridden.

Run it directly or through the pre-commit hook of the same name:

    python scripts/check_button_cascade.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: The CSS the plugin ships (esbuild concatenates these into `dist/styles.css`).
CSS_FILES = [
    "packages/ark-obsidian/styles.css",
    "packages/ark-ui/src/tokens.css",
    "packages/ark-ui/src/splitDiff/splitDiff.css",
]
#: Where a class name can be attached to a `<button>`.
BUTTON_SOURCE_DIRS = ["packages/ark-obsidian/src", "packages/ark-ui/src"]
SKIP_DIRS = {"__tests__", "node_modules", "__pycache__", "dist", "harness"}

#: Properties Obsidian's own `button:not(.clickable-icon)` rule also declares, so a bare-class
#: declaration of one of them cannot win.
SENSITIVE = {
    "height",
    "min-height",
    "padding",
    "padding-top",
    "padding-right",
    "padding-bottom",
    "padding-left",
    "background",
    "background-color",
    "border",
    "border-color",
    "border-width",
    "border-radius",
    "color",
    "box-shadow",
    "font-size",
    "font-family",
    "line-height",
}

#: A bare class selector alone on its line: `.ark-thing {` (no element, no descendant/child).
RULE_HEAD_RE = re.compile(r"^(\.ark-[a-z0-9-]+)\s*\{\s*$")

#: A `<button ... class="ark-a ark-b">` (and the JSX/`createEl` equivalents the host uses).
BUTTON_CLASS_RES = [
    re.compile(r"<button[^>]*?class(?:Name)?=(?:\"|')([^\"']+)(?:\"|')", re.S),
    re.compile(r"createEl\(\s*['\"]button['\"][^)]*?cls:\s*['\"]([^'\"]+)['\"]", re.S),
    re.compile(r"createEl\(\s*['\"]button['\"][^)]*?class(?:Name)?:\s*['\"]([^'\"]+)['\"]", re.S),
]

#: Plugin views (`plugins/*/view.js`) inline their stylesheet in `const VIEW_CSS = \`...\`;` and
#: construct buttons through `btn('ark-...', ...)` or `el('button', 'ark-...', ...)`.
PLUGIN_VIEW_CSS_RE = re.compile(r"const\s+VIEW_CSS\s*=\s*`([\s\S]*?)`")
PLUGIN_BUTTON_CLASS_RE = re.compile(
    r"""\b(?:btn\(|el\(\s*['"]button['"]\s*,)\s*['"]([^'"]+)['"]"""
)
PLUGIN_BARE_RULE_RE = re.compile(r"(?:^|[\n}])\s*(\.ark-[a-z0-9-]+)\s*\{([^}]*)\}")

#: Pre-existing bare-class button rules in older plugin views, frozen as a ratchet: existing
#: entries are grandfathered until those views are touched, while `gardener` and every future
#: plugin view have zero exemptions and older views cannot add new bare-class button rules.
LEGACY_PLUGIN_EXEMPT: dict[str, frozenset[str]] = {
    "plugins/collect/view.js": frozenset({
        ".ark-collect-btn",
        ".ark-collect-btn-primary",
        ".ark-collect-detail-action",
        ".ark-collect-manage-btn",
        ".ark-collect-side-chip",
        ".ark-collect-side-link",
        ".ark-collect-tab",
        ".ark-collect-tag-remove",
    }),
    "plugins/tasks/view.js": frozenset({
        ".ark-tasks-btn",
        ".ark-tasks-btn-ghost",
        ".ark-tasks-btn-primary",
        ".ark-tasks-cal-day",
        ".ark-tasks-cal-nav",
        ".ark-tasks-card-title",
        ".ark-tasks-check",
        ".ark-tasks-dopen",
        ".ark-tasks-fchip",
        ".ark-tasks-flow-name",
        ".ark-tasks-wtab",
    }),
}


def _strip_comments(text: str) -> str:
    """Drop `/* ... */` so a commented-out rule never counts as a declaration."""
    return re.sub(r"/\*[\s\S]*?\*/", "", text)


def shipped_css() -> str:
    parts = []
    for rel in CSS_FILES:
        path = ROOT / rel
        if path.is_file():
            parts.append(_strip_comments(path.read_text(encoding="utf-8", errors="replace")))
    return "\n".join(parts)


def bare_rules(css: str) -> dict[str, set[str]]:
    """Every bare `.ark-*` class rule, mapped to the cascade-sensitive properties it declares."""
    out: dict[str, set[str]] = {}
    current: str | None = None
    depth = 0
    for raw in css.splitlines():
        line = raw.strip()
        head = RULE_HEAD_RE.match(line)
        if head and depth == 0:
            current = head.group(1)
            out.setdefault(current, set())
            depth = 1
            continue
        if current is None:
            continue
        if line.startswith("}"):
            depth -= 1
            if depth <= 0:
                current = None
                depth = 0
            continue
        if depth != 1:
            continue
        prop = line.split(":", 1)[0].strip().lower() if ":" in line else ""
        if prop in SENSITIVE:
            out[current].add(prop)
    return {cls: props for cls, props in out.items() if props}


def button_classes() -> set[str]:
    """Every `ark-*` class token the sources attach to a `<button>`."""
    found: set[str] = set()
    for rel in BUTTON_SOURCE_DIRS:
        base = ROOT / rel
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.suffix not in {".ts", ".tsx", ".js", ".jsx"}:
                continue
            if SKIP_DIRS & set(path.parts):
                continue
            text = _strip_comments(path.read_text(encoding="utf-8", errors="replace"))
            for pattern in BUTTON_CLASS_RES:
                for match in pattern.finditer(text):
                    for token in match.group(1).split():
                        if token.startswith("ark-"):
                            found.add(f".{token}")
    return found


def plugin_view_problems() -> tuple[list[str], int]:
    """Check `plugins/*/view.js` inlined `VIEW_CSS` against the same button-cascade rule."""
    problems: list[str] = []
    checked = 0
    plugins_dir = ROOT / "plugins"
    if not plugins_dir.is_dir():
        return problems, checked
    for path in sorted(plugins_dir.glob("*/view.js")):
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        match = PLUGIN_VIEW_CSS_RE.search(text)
        if not match:
            continue
        checked += 1
        css = _strip_comments(match.group(1))
        buttons: set[str] = set()
        for bm in PLUGIN_BUTTON_CLASS_RE.finditer(text):
            for token in bm.group(1).split():
                if token.startswith("ark-"):
                    buttons.add(f".{token}")
        qualified = set(re.findall(r"button(\.ark-[a-z0-9-]+)", css))
        bare: dict[str, set[str]] = {}
        for rm in PLUGIN_BARE_RULE_RE.finditer(css):
            cls, body = rm.group(1), rm.group(2)
            props = {decl.split(":", 1)[0].strip().lower() for decl in body.split(";") if ":" in decl}
            hit = props & SENSITIVE
            if hit:
                bare.setdefault(cls, set()).update(hit)
        exempt = LEGACY_PLUGIN_EXEMPT.get(rel, frozenset())
        for cls in sorted((buttons & bare.keys()) - qualified - exempt):
            props = ", ".join(sorted(bare[cls]))
            problems.append(
                f"{rel} {cls}: bare-class rule declares {props} and no `button{cls}` restatement"
            )
    return problems, checked


def main() -> int:
    css = shipped_css()
    if not css:
        print("check_button_cascade: no shipped CSS found — is the repo checkout complete?")
        return 2

    rules = bare_rules(css)
    buttons = button_classes()
    qualified = set(re.findall(r"button(\.ark-[a-z0-9-]+)", css))

    problems: list[str] = []
    for cls in sorted(buttons & rules.keys()):
        if cls in qualified:
            continue
        props = ", ".join(sorted(rules[cls]))
        problems.append(f"{cls}: bare-class rule declares {props} and no `button{cls}` restatement")

    plugin_problems, plugin_views_checked = plugin_view_problems()
    problems.extend(plugin_problems)

    if problems:
        print("a <button> styled through a bare class loses to Obsidian's `button:not(.clickable-icon)`:")
        for problem in problems:
            print(f"  {problem}")
        print()
        print("fix: restate those properties on the element-qualified selector, place the rule")
        print("after the panel-wide button reset in styles.css (or VIEW_CSS), and add the host-side style:")
        print("  button.ark-thing { height: 28px; min-height: 0; ... }")
        return 1

    print(
        f"button cascade ok ({len(buttons)} classes used on <button>, "
        f"{len(rules)} bare-class rules checked, {plugin_views_checked} plugin views checked)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
