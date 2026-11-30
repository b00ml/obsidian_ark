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
 * Scope is the shared-primitive layer (`packages/ark-ui/src`) — the vocabulary every shell
 * builds on must be fully styled. Host-side ark-obsidian classes are exempt on purpose: a
 * class there may legitimately be a structural JS hook riding Obsidian's native styles; the
 * DESIGN.md real-browser pass is the authority for host visuals.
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
});
