import { describe, expect, it } from 'vitest';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

/**
 * Guardrail for the jsdom blind spot that a browser pass had to catch by hand: an `ark-*`
 * class a component emits with no matching rule anywhere in the shipped CSS renders unstyled
 * while every unit test stays green. FilterBar/StatusBadge/EmptyState shipped exactly that way
 * in Spec 3a and only the Ticket 06 Chromium screenshots exposed it.
 *
 * Two layers are checked:
 *
 * 1. The shared-primitive layer (`packages/ark-ui/src`) must be **fully** styled — the vocabulary
 *    every shell builds on has no legitimate unstyled class.
 * 2. The host layer (`packages/ark-obsidian/src`) is checked too, but against an explicit
 *    exemption list: a host class may legitimately be a structural JS hook riding Obsidian's
 *    native styles, or a state modifier whose parent rule already carries the visuals. The
 *    exemption being a written list is the point — before it existed, "deliberately unstyled"
 *    and "nobody wrote the rule" were indistinguishable, and Spec 3b shipped
 *    `ark-turn-cost`/`ark-inline-rewrite-ask`/`ark-selection-tags` with no CSS at all.
 *
 * The check is existence, not styling depth: every static class token (or the static prefix of
 * a dynamic family like `ark-badge-${tone}`) must appear somewhere in the CSS the plugin
 * actually ships (styles.css + the ark-ui tokens/splitDiff stylesheets appended by esbuild).
 */

const obsidianSrc = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const repoRoot = path.resolve(obsidianSrc, '..', '..', '..');
const arkUiSrc = path.resolve(obsidianSrc, '..', '..', 'ark-ui', 'src');

const CSS_FILES = [
  'packages/ark-obsidian/styles.css',
  'packages/ark-ui/src/tokens.css',
  'packages/ark-ui/src/splitDiff/splitDiff.css',
];

/**
 * Host classes that intentionally carry no CSS of their own.
 *
 * Each entry names *why*, so the next reader can tell a decision from an omission:
 * - `structural hook`: the class exists for `querySelector`/`addClass` bookkeeping, and the
 *   element it marks is styled by an ancestor rule or by Obsidian itself.
 * - `state modifier`: a boolean flag whose visuals live on the parent rule.
 */
const OBSIDIAN_EXEMPT_CLASSES: Record<string, 'structural hook' | 'state modifier'> = {
  // Not CSS classes at all: the MCP client's advertised name/version strings.
  'ark-core': 'structural hook',
  'ark-v2': 'structural hook',
  // Obsidian view type id, set by `registerView`.
  'ark-main-view': 'structural hook',
  // Bookkeeping markers whose element is styled by `.ark-menu` / `.ark-session-row`.
  'ark-menu-btn': 'structural hook',
  'ark-session-row-last': 'state modifier',
  'ark-filter-chip-active': 'state modifier',
  // The rating bar's settled state and its three controls: `.ark-turn-feedback` and
  // `.ark-feedback-btn` own the visuals, these only say which one it is.
  'ark-turn-feedback-done': 'state modifier',
  'ark-feedback-up': 'state modifier',
  'ark-feedback-down': 'state modifier',
  'ark-feedback-submit': 'state modifier',
  // A trace step's success flag; `.ark-trace-step-result` owns the visuals.
  'ark-trace-step-result-ok': 'state modifier',
  // The diff mount inside `.ark-history-diff`; the shared SplitDiffView renders inside it.
  'ark-history-diff-mount': 'structural hook',
  // Dynamic family prefix (`.ark-setting-<key>` built at runtime).
  'ark-setting-': 'structural hook',
  // TODO(known gap, out of Spec 3b's scope): the plugin-settings block and the reminder
  // notification's location row ship unstyled. Listed here so the gap is visible rather than
  // silently passing; remove these entries once the rules exist.
  'ark-plugin-settings': 'structural hook',
  'ark-plugin-setting': 'structural hook',
  'ark-plugin-setting-hint': 'structural hook',
  'ark-plugin-settings-error': 'structural hook',
  'ark-notification-location': 'structural hook',
};

function collectSources(dir: string): string[] {
  const out: string[] = [];
  const walk = (current: string) => {
    for (const entry of readdirSync(current)) {
      const full = path.join(current, entry);
      if (entry === '__tests__' || entry === 'harness') continue;
      if (statSync(full).isDirectory()) walk(full);
      else if (/\.(tsx?|jsx?)$/.test(entry)) out.push(full);
    }
  };
  walk(dir);
  return out;
}

function stripComments(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/(^|[^:'"\\])\/\/.*$/gm, '$1');
}

/** Import/export lines carry package names (`ark-ui`), never class names. */
function dropImportLines(source: string): string {
  return source
    .split('\n')
    .filter((line) => !/^\s*(?:import|export)\b.*\bfrom\b/.test(line))
    .filter((line) => !/^\s*import\s+['"]/.test(line))
    .join('\n');
}

function extractClassTokens(source: string): Set<string> {
  const text = dropImportLines(stripComments(source))
    // data-ark-* are attributes (mount roots, theme switches), not classes.
    .replace(/data-ark-[a-z0-9-]+/g, '');
  const tokens = text.match(/ark-[a-z0-9][a-z0-9-]*/g) ?? [];
  return new Set(tokens);
}

describe('ark-* class coverage in shipped CSS', () => {
  const sources = collectSources(arkUiSrc).map((file) => readFileSync(file, 'utf-8'));

  const shippedCss = CSS_FILES.map((rel) =>
    readFileSync(path.join(repoRoot, rel), 'utf-8'),
  ).join('\n');

  const tokens = new Set<string>();
  for (const source of sources) for (const token of extractClassTokens(source)) tokens.add(token);

  it('found components to check (guardrail sanity)', () => {
    expect(tokens.size).toBeGreaterThan(20);
    expect(shippedCss.length).toBeGreaterThan(10000);
  });

  it('every emitted ark-* class (or dynamic-family prefix) exists in the shipped CSS', () => {
    const missing = [...tokens].filter((token) => !shippedCss.includes(token)).sort();
    expect(
      missing,
      'classes emitted by source but absent from shipped CSS (styles.css + tokens.css + ' +
        'splitDiff.css). Add host-side styles for them, or drop the class from the source.',
    ).toEqual([]);
  });

  /* The CM6 underlines are painted from `src/annotationEditor.ts`, which this suite does not walk
     (it collects `ark-ui` sources only). Their class names are built by concatenation
     (`ark-ann-tag-` + tag), so the guardrail is stated directly: every tag the contract allows
     must have a rule, or a remark of that intent paints an invisible line in Obsidian while every
     unit test stays green — the exact failure this file was written for. */
  it('every annotation intent has an underline rule in the shipped CSS', () => {
    const intents = ['delete', 'rewrite', 'expand', 'verify', 'idea'];
    const missing = ['ark-ann-underline', ...intents.map((tag) => `ark-ann-tag-${tag}`)].filter(
      (token) => !shippedCss.includes(token),
    );

    expect(missing, 'add the missing rule to packages/ark-obsidian/styles.css').toEqual([]);
  });

  it('the highlighted annotation row is styled', () => {
    expect(shippedCss).toContain('ark-annotation-row-active');
  });

  /* The host layer, gated against the written exemption list above. This is the check that would
     have caught Spec 3b's three unstyled classes before a hand-run Chromium pass did. */
  it('every host class is either styled or listed as deliberately unstyled', () => {
    const hostSources = collectSources(obsidianSrc).map((file) => readFileSync(file, 'utf-8'));
    const emitted = new Set<string>();
    for (const source of hostSources) for (const token of extractClassTokens(source)) emitted.add(token);

    expect(emitted.size, 'found host sources to check').toBeGreaterThan(40);

    const unaccounted = [...emitted]
      .filter((token) => !shippedCss.includes(token))
      .filter((token) => !(token in OBSIDIAN_EXEMPT_CLASSES))
      // A dynamic family (`ark-setting-<key>`) never appears literally in the CSS; its static
      // prefix is what the exemption list registers.
      .filter(
        (token) =>
          !Object.keys(OBSIDIAN_EXEMPT_CLASSES).some(
            (exempt) => exempt.endsWith('-') && token.startsWith(exempt),
          ),
      )
      .sort();

    expect(
      unaccounted,
      'host classes emitted but neither styled nor exempted. Either add the rule to ' +
        'packages/ark-obsidian/styles.css, or add the class to OBSIDIAN_EXEMPT_CLASSES with the ' +
        'reason it carries no CSS of its own.',
    ).toEqual([]);
  });

  it('the exemption list stays honest: every entry is still emitted and still unstyled', () => {
    const hostSources = collectSources(obsidianSrc).map((file) => readFileSync(file, 'utf-8'));
    const emitted = new Set<string>();
    for (const source of hostSources) for (const token of extractClassTokens(source)) emitted.add(token);

    // Some entries are not quoted class literals in the usual position (an MCP client name, a
    // dynamic `.ark-setting-<key>` family), so presence is checked by substring, not equality.
    const raw = hostSources.join('\n');

    const stale = Object.keys(OBSIDIAN_EXEMPT_CLASSES)
      .filter((token) => {
        const present = emitted.has(token) || raw.includes(token);
        const styled = shippedCss.includes(token);
        // A dynamic family prefix (`ark-setting-`) can never be "styled" as a whole token; only
        // its static shape matters, so it is exempt from the styled half of the check.
        const prefixFamily = token.endsWith('-');
        return !present || (!prefixFamily && styled);
      })
      .sort();

    expect(stale, 'exemption entries that are no longer needed (drop them)').toEqual([]);
  });
});
