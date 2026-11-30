/**
 * Three checks the ark-ui harness can make deterministically in a real browser.
 *
 * Every visual pass before this file re-wrote the same ad-hoc `getBoundingClientRect` /
 * `getComputedStyle` probes by hand (three times in Spec 3a/3b). This keeps the three that are
 * both *worth* automating and *stable under UI change*:
 *
 *   1. horizontal overflow — no box's content is wider than the box
 *   2. focus ring — every ark-* interactive control shows the 2px project ring
 *   3. host override — every button the stylesheet gives a height renders on the grid, never 30px
 *
 * All three derive what to look at from the loaded stylesheets and the DOM, so adding a component
 * or a rule never requires editing this file.
 *
 * What is deliberately NOT here:
 *   - **4px grid over computed style.** It asks "is this measured number a multiple of 4", which
 *     `margin: auto`, UA element metrics and content-sized boxes all break. The question that
 *     actually matters — "did a human write `padding: 13px`?" — is a plain-text fact about the
 *     stylesheet, so it belongs in a static check, not a browser probe. (New components' spacing
 *     stays a human judgement in the DESIGN.md §6 pass; see `docs/agents/review-checklist.md`.)
 *   - **A stylesheet-only mode.** `scripts/check_button_cascade.py` already answers "is every bare
 *     class restated on `button.<class>`?" across nine properties and both source trees. A second
 *     implementation with a narrower rule would be two sources of truth that can disagree.
 *   - **Whether it looks right.** Rhythm, hue and optical alignment are the human's call.
 *
 * Usage — no dependencies, two steps:
 *
 *   1. `cd packages/ark-ui && npm run harness`, then open `harness/static/index.html`
 *      (file:// or any static server; the page is fully offline).
 *   2. `node packages/ark-ui/harness/measure.mjs --print`, paste the output into devtools.
 *
 * It returns `{ok, findings, summary}` and logs a table. Paste that table into the ticket's
 * acceptance comment; a clean run is the evidence that the checkable half of DESIGN.md §6 holds.
 */

import { fileURLToPath } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));

/**
 * The page-side probe, as an array of lines joined with `\n`.
 *
 * Written this way rather than as one template literal: the probe's own comments and messages
 * contain backticks and `${`, which would terminate a template early.
 */
const PROBE_LINES = [
  '(() => {',
  '  const findings = [];',
  '  const say = (kind, where, detail) => findings.push({ kind, where, detail });',
  '  const label = (el) => {',
  "    const cls = (el.className || '').toString().split(/\\s+/).filter(Boolean).slice(0, 2).join('.');",
  "    return el.tagName.toLowerCase() + (cls ? '.' + cls : '');",
  '  };',
  '  const isOurControl = (el) => [...el.classList].some((c) => c.startsWith(\'ark-\'));',
  '',
  '  const preview = document.querySelector(\'.ark-preview\');',
  '  if (!preview) {',
  "    return { ok: false, findings: [], summary: 'measure: no .ark-preview on this page - open harness/static/index.html' };",
  '  }',
  '',
  '  // ---------------------------------------------------- 1. horizontal overflow',
  '  // scrollWidth > clientWidth on a box that does not scroll means its content is clipped or the',
  '  // layout is wider than its container. A box that scrolls on purpose is not a defect.',
  '  for (const el of preview.querySelectorAll(\'*\')) {',
  '    if (!el.clientWidth) continue;',
  "    const ox = getComputedStyle(el).overflowX;",
  "    if (ox === 'auto' || ox === 'scroll') continue;",
  '    const over = el.scrollWidth - el.clientWidth;',
  "    if (over > 1) say('overflow', label(el), el.scrollWidth + ' > ' + el.clientWidth + ' (+' + over + 'px)');",
  '  }',
  '',
  '  // --------------------------------------------------------- 2. focus ring',
  '  // DESIGN.md §5: every clickable element needs a visible ring. Only ark-* controls are judged:',
  '  // a bare host input keeps the host\'s own ring (browser default 1px auto is correct there).',
  '  // Disabled controls are skipped because :focus-visible ignores them by design.',
  '  const seenRing = new Set();',
  "  for (const el of preview.querySelectorAll('button, input, textarea')) {",
  '    if (!isOurControl(el)) continue;',
  '    const cs = getComputedStyle(el);',
  "    if (cs.display === 'none' || el.disabled) continue;",
  '    const key = label(el);',
  '    if (seenRing.has(key)) continue;',
  '    seenRing.add(key);',
  '    el.focus();',
  '    const fs = getComputedStyle(el);',
  '    const width = parseFloat(fs.outlineWidth) || 0;',
  "    if (width < 2 || fs.outlineStyle !== 'solid') {",
  "      say('focus-ring', key, 'outline is ' + fs.outlineWidth + ' ' + fs.outlineStyle + ', expected a 2px solid project ring');",
  '    }',
  '    el.blur();',
  '  }',
  '',
  '  // ----------------------------------------------------- 3. host button height',
  '  // Which classes have an authored *fixed* height is read from the loaded stylesheets. A button',
  '  // sized by its content (.ark-session-main is a flex column whose two text lines set 51px) is',
  '  // not judged: no rule pinned it, so there is nothing for the host to override and nothing',
  '  // that can be off-grid. Only an explicit `height` on the ark class is evidence of the',
  '  // DESIGN.md §4 cascade hazard; `min-height` alone is not.',
  '  const authoredHeights = new Set();',
  '  for (const sheet of document.styleSheets) {',
  '    let rules;',
  '    try { rules = sheet.cssRules; } catch { continue; }',
  '    for (const rule of rules) {',
  '      if (!rule.selectorText || !rule.style) continue;',
  '      if (!rule.style.height) continue;',
  '      // `height: auto` is a deliberate "size to content" declaration, not a pinned pixel',
  '      // height: nothing can be off-grid and the host cannot override an auto. Real example:',
  '      // `.ark-session-main` sets `height: auto` and legitimately renders 51px.',
  "      if (rule.style.height.trim().toLowerCase() === 'auto') continue;",
  "      for (const m of rule.selectorText.matchAll(/button\\.(ark-[a-z0-9-]+)/g)) authoredHeights.add(m[1]);",
  '    }',
  '  }',
  '  if (authoredHeights.size === 0) {',
  "    return { ok: false, findings, summary: 'measure: no button.<class> height rules found in the loaded stylesheets - is harness.css loaded?' };",
  '  }',
  '  const seenButton = new Set();',
  "  for (const btn of preview.querySelectorAll('button')) {",
  "    const cls = [...btn.classList].find((c) => c.startsWith('ark-'));",
  '    if (!cls || !authoredHeights.has(cls)) continue;',
  '    const cs = getComputedStyle(btn);',
  "    if (cs.display === 'none') continue;",
  '    const h = Math.round(btn.getBoundingClientRect().height);',
  '    if (!h) continue;',
  '    const key = label(btn);',
  '    if (seenButton.has(key)) continue;',
  '    seenButton.add(key);',
  "    if (Math.abs(h - 30) < 0.5) say('button-height', key, 'renders 30px: the host --input-height won, so this class needs button.<class> (DESIGN.md §4)');",
  "    else if (Math.abs(h % 4) > 0.5) say('button-height', key, 'renders ' + h + 'px, not a multiple of 4');",
  '  }',
  '',
  '  const ok = findings.length === 0;',
  '  const kinds = [...new Set(findings.map((f) => f.kind))];',
  '  const summary = ok',
  "    ? 'DESIGN.md section 6 (checkable half): clean - ' + preview.querySelectorAll('button').length + ' buttons, no overflow, focus rings present, no host override'",
  "    : findings.length + ' finding(s): ' + kinds.join(', ');",
  "  if (typeof console !== 'undefined' && console.table) console.table(findings);",
  '  return { ok, findings, summary };',
  '})()',
];

export const MEASURE_EXPRESSION = PROBE_LINES.join('\n');

function main() {
  const args = process.argv.slice(2);
  if (args.includes('--print')) {
    process.stdout.write(`${MEASURE_EXPRESSION}\n`);
    return 0;
  }
  console.log('measure.mjs - three deterministic browser checks, no dependencies.\n');
  console.log('  1. cd packages/ark-ui && npm run harness');
  console.log('  2. open harness/static/index.html in Chromium');
  console.log('  3. node packages/ark-ui/harness/measure.mjs --print   (paste into devtools)\n');
  console.log('Checks: horizontal overflow, focus rings, host button-height override.');
  return 0;
}

if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url))) {
  process.exit(main());
}
