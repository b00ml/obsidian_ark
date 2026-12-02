import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PluginViews } from '../pluginViews';
import { saveResult } from './fixtures/result';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
vi.stubGlobal('document', dom.window.document);
/** The view's mount disposer: the shell owns it in production, the tests call it here. */
let disposeMount: (() => void) | null = null;
afterEach(() => {
  disposeMount?.();
  disposeMount = null;
  dom.window.document.body.replaceChildren();
  vi.useRealTimers();
});

// The real plugin frontend is the test subject, served exactly as the shell loads it.
const asset = readFileSync(new URL('../../../../plugins/gardener/view.js', import.meta.url), 'utf8');

function harness(handler: (url: string, init?: RequestInit) => Promise<Response>) {
  const openNote = vi.fn();
  const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/v1/plugins')) return new Response(JSON.stringify({ plugins: [
      { name: 'gardener', state: 'enabled', version: '0.1.0', error: null, trusted: true,
        view: '/v1/plugins/gardener/assets/view.js', settings: true, notifications: false },
    ] }));
    if (url.endsWith('/assets/view.js')) return new Response(asset);
    return await handler(url, init);
  });
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), openNote,
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  return { views, openNote, fetcher };
}

/**
 * Mount the view and wait for its first load to land.
 *
 * The await target is the folder line the load writes, not any text the static shell carries:
 * the loaded-state signal has to be something only the async path produces, or `waitFor` returns
 * on the CSS/hint markup and every later assertion races the fetch.
 */
async function mounted(
  h: ReturnType<typeof harness>,
  loaded: (container: HTMLElement) => boolean = container =>
    (container.querySelector('.ark-gardener-folder')?.textContent ?? '').startsWith('成熟笔记文件夹：'),
): Promise<HTMLElement> {
  await h.views.refresh();
  const container = dom.window.document.createElement('div');
  dom.window.document.body.append(container);
  disposeMount = h.views.views[0]!.mount(container) || null;
  await vi.waitFor(() => expect(loaded(container)).toBe(true));
  return container;
}

const jobRows = (container: HTMLElement) => [...container.querySelectorAll('.ark-gardener-job')];

/* ------------------------------------------------ reading the view's own CSS ---
   Two rules in DESIGN.md are properties of the *shipped* stylesheet plus the DOM the view builds,
   not of any single node a test could grab: "a button must get its box from our rules, never the
   host's" (§4) and "no card inside a card" (§1). Both are asserted by parsing `VIEW_CSS` out of the
   rendered `<style>` element and matching it against the rendered tree, so the test reads what the
   browser would read instead of a copy of the rules that can drift.
   The parser only needs the subset this file writes: flat rules, comma-separated selectors, no
   nesting - and it takes the *subject* of each selector (its rightmost compound), so a descendant
   rule like `.ark-gardener-source input` counts for `input`, not for `.ark-gardener-source`. */

interface CssRule { selectors: string[]; body: Record<string, string> }

/** The stylesheet with `@media` / `@container` blocks removed: their bodies are conditional, so
 *  folding them into the unconditional rule list would misreport a style as always applied. */
function unconditionalCss(css: string): string {
  let out = '';
  let index = 0;
  while (index < css.length) {
    const at = css.indexOf('{', index);
    if (at < 0) { out += css.slice(index); break; }
    const prelude = css.slice(index, at);
    if (!/@(?:media|container)\b/.test(prelude)) { out += prelude + '{'; index = at + 1; continue; }
    // Skip the balanced block, keeping its prelude out of the result entirely.
    let depth = 1;
    let cursor = at + 1;
    while (cursor < css.length && depth > 0) {
      if (css[cursor] === '{') depth += 1;
      else if (css[cursor] === '}') depth -= 1;
      cursor += 1;
    }
    index = cursor;
  }
  return out;
}

function viewRules(container: HTMLElement): CssRule[] {
  const css = unconditionalCss(container.querySelector('style')!.textContent!);
  return [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, selectorList, body]) => ({
    selectors: selectorList!.split(',').map(selector => selector.trim()).filter(Boolean),
    body: Object.fromEntries((body!.match(/[\w-]+\s*:[^;]+/g) ?? [])
      .map(declaration => {
        const at = declaration.indexOf(':');
        return [declaration.slice(0, at).trim(), declaration.slice(at + 1).trim()];
      })),
  }));
}

/** The classes a selector's subject carries: its rightmost compound, pseudo-classes stripped. */
const subjectClasses = (selector: string): string[] => {
  const subject = selector.split(/[\s>+~]+/).filter(Boolean).pop() ?? '';
  return [...subject.replace(/::?[\w-]+(\([^)]*\))?/g, '').matchAll(/\.([\w-]+)/g)]
    .map(match => match[1]!);
};

/** Every declaration any rule applying to this class makes, later rules winning. */
function styleOf(rules: CssRule[], className: string): Record<string, string> {
  return rules
    .filter(rule => rule.selectors.some(selector => subjectClasses(selector).includes(className)))
    .reduce<Record<string, string>>((all, rule) => ({ ...all, ...rule.body }), {});
}

/** Does this class reach a rule that declares `prop`? */
const declares = (rules: CssRule[], className: string, prop: string): boolean =>
  styleOf(rules, className)[prop] !== undefined;

const click = (node: Element | null | undefined) =>
  (node as HTMLElement).dispatchEvent(new dom.window.Event('click', { bubbles: true }));

// The job rows the view renders: an unfinished job, a finished one with a full report, a merged
// target, a finished one whose report could not be parsed, and a failed one.
const running = {
  id: 'job-running', kind: 'synthesize', status: 'running', entry: 'folder', folder: '整理/',
  material: '笔记', target: null, sources: [{ path: '笔记/甲.md', content_hash: 'a' }],
  source_count: 1, report: null, report_is_valid: false, result_text: '',
  error: null, commit: null, usage: { input: 0, output: 0 },
  created_at: '2026-12-01T10:00:00+08:00', started_at: '2026-12-01T10:00:01+08:00', ended_at: null,
};

const reported = {
  id: 'job-reported', kind: 'synthesize', status: 'succeeded', entry: 'paths', folder: '整理/',
  material: null, target: null,
  sources: [{ path: '笔记/甲.md', content_hash: 'a' }, { path: '笔记/乙.md', content_hash: 'b' }],
  source_count: 2,
  report: {
    created: [{ path: '整理/甲乙两篇的实证结论.md', sources: ['笔记/甲.md', '笔记/乙.md'] }],
    modified: [],
    deletions: [],
  },
  report_is_valid: true, result_text: '已整理出《甲乙两篇的实证结论》。',
  error: null, commit: 'abc1234', usage: { input: 10, output: 5 },
  created_at: '2026-12-01T09:00:00+08:00', started_at: '2026-12-01T09:00:01+08:00',
  ended_at: '2026-12-01T09:02:00+08:00',
};

const merged = {
  id: 'job-merged', kind: 'synthesize', status: 'succeeded', entry: 'paths', folder: '整理/',
  material: null, target: '整理/已有成熟笔记.md',
  sources: [{ path: '笔记/丙.md', content_hash: 'c' }],
  source_count: 1,
  report: {
    created: [],
    modified: [{ path: '整理/已有成熟笔记.md', sources: ['笔记/丙.md'] }],
    deletions: [],
  },
  report_is_valid: true, result_text: '已并入已有笔记。',
  error: null, commit: 'def5678', usage: { input: 8, output: 4 },
  created_at: '2026-12-01T08:00:00+08:00', started_at: '2026-12-01T08:00:01+08:00',
  ended_at: '2026-12-01T08:01:00+08:00',
};

const invalidReport = {
  id: 'job-invalid', kind: 'synthesize', status: 'succeeded', entry: 'tag', folder: '整理/',
  material: '结论', target: null,
  sources: [{ path: '笔记/甲.md', content_hash: 'a' }],
  source_count: 1, report: null, report_is_valid: false,
  result_text: '我整理了一下，但忘了附报告。',
  error: null, commit: 'aaa1111', usage: { input: 3, output: 2 },
  created_at: '2026-12-01T07:00:00+08:00', started_at: '2026-12-01T07:00:01+08:00',
  ended_at: '2026-12-01T07:01:00+08:00',
};

const failed = {
  id: 'job-failed', kind: 'synthesize', status: 'failed', entry: 'folder', folder: '整理/',
  material: '笔记', target: null, sources: [], source_count: 0,
  report: null, report_is_valid: false, result_text: '',
  error: 'model 调用失败：503', commit: null, usage: { input: 0, output: 0 },
  created_at: '2026-12-01T06:00:00+08:00', started_at: '2026-12-01T06:00:01+08:00',
  ended_at: '2026-12-01T06:00:05+08:00',
};

const library = { folder: '整理/', jobs: [running, reported, merged, invalidReport, failed] };

// Ticket 05: a finished job whose report carries deletion suggestions, and one whose execution has
// already happened. The suggestion rows are what the report pane must turn into checkboxes.
const withDeletions = {
  ...reported,
  id: 'job-deletions',
  report: {
    created: [{ path: '整理/甲乙两篇的实证结论.md', sources: ['笔记/甲.md', '笔记/乙.md'] }],
    modified: [],
    deletions: [
      { path: '笔记/甲.md', absorbed_by: '整理/甲乙两篇的实证结论.md', reason: '结论已全部并入该笔记', outcome: null },
      { path: '笔记/乙.md', absorbed_by: '整理/甲乙两篇的实证结论.md', reason: '结论已全部并入该笔记', outcome: null },
    ],
  },
  execution: null,
  created_at: '2026-12-01T05:00:00+08:00', ended_at: '2026-12-01T05:01:00+08:00',
};

const executed = {
  ...withDeletions,
  id: 'job-executed',
  report: {
    ...withDeletions.report,
    deletions: [
      { path: '笔记/甲.md', absorbed_by: '整理/甲乙两篇的实证结论.md', reason: '结论已全部并入该笔记', outcome: '已删除' },
      { path: '笔记/乙.md', absorbed_by: '整理/甲乙两篇的实证结论.md', reason: '结论已全部并入该笔记', outcome: '未选' },
    ],
  },
  execution: {
    executed_at: '2026-12-01T05:02:00+08:00',
    results: [
      { path: '笔记/甲.md', outcome: '已删除' },
      { path: '笔记/乙.md', outcome: '未选' },
    ],
    summary: 'deleted 笔记/甲.md',
  },
  created_at: '2026-12-01T04:00:00+08:00', ended_at: '2026-12-01T04:01:00+08:00',
};

const withSuggestions = { folder: '整理/', jobs: [withDeletions, executed] };

const notes = { notes: [
  { path: '笔记/甲.md', title: '甲' },
  { path: '笔记/乙.md', title: '乙' },
] };

// Ticket 06's records. A plan job carries `clusters` / `plan_is_valid` / `scope` / `text` and no
// report at all - which is what the backend's `job_view` emits for `kind: plan` - so the view's
// assertions here are about a record the server really produces, not a shape the test invented.
const planned = {
  id: 'job-plan', kind: 'plan', status: 'succeeded', entry: null, folder: null,
  material: null, target: null, sources: [], source_count: 0,
  report: null, report_is_valid: false,
  scope: 'vault', text: null, clusters: [
    { name: '甲乙两篇的实证结论',
      description: '两篇都在同一周记了结论，可以合成一篇带出处的实证综述。',
      notes: ['笔记/甲.md', '笔记/乙.md'] },
    { name: '学习笔记的整理', description: '单独一篇学习记录，够独立成文。',
      notes: ['笔记/乙.md'] },
  ],
  plan_is_valid: true, candidate_count: 4, cluster_count: 2,
  result_text: '分成两类。',
  error: null, commit: null, usage: { input: 20, output: 8 },
  created_at: '2026-12-01T11:00:00+08:00', started_at: '2026-12-01T11:00:01+08:00',
  ended_at: '2026-12-01T11:00:30+08:00',
};

const plannedTopic = {
  ...planned, id: 'job-plan-topic', scope: 'topic', text: '结合库内笔记写一份记忆方向的学习计划',
  clusters: [{
    name: '关于 Agent 记忆的资料',
    description: '库里就是这几篇，够写一篇。',
    notes: ['笔记/甲.md'],
  }],
  candidate_count: 2, cluster_count: 1,
};

const brokenPlan = {
  ...planned, id: 'job-plan-broken', scope: 'topic', text: '整理一下',
  clusters: [], plan_is_valid: false, candidate_count: 2, cluster_count: 0,
  result_text: '我规划了一下，但忘了附代码块。',
};

const served = (body: unknown) => async () => new Response(JSON.stringify(body));

describe('the gardener workbench view', () => {
  it('registers one view and shows the configured mature-note folder', async () => {
    const h = harness(served(library));
    await h.views.refresh();
    expect(h.views.views.map(v => v.id)).toEqual(['plugin:gardener/workbench']);
    expect(h.views.views[0]!.label).toBe('知识园丁');
    expect(h.views.views[0]!.icon).toBe('sprout');

    const container = await mounted(h);
    expect(saveResult('gardener-view-folder', {
      folderShown: container.querySelector('.ark-gardener-folder')?.textContent,
      entries: [...container.querySelectorAll('.ark-gardener-entry')].map(b => b.textContent),
    })).toEqual({
      folderShown: '成熟笔记文件夹：整理/',
      entries: ['目录', '标签', '手动多选'],
    });
  });

  it('offers the three material entries and switches the visible panel', async () => {
    const h = harness(served(library));
    const container = await mounted(h);
    const panels = () => ({
      folder: !(container.querySelector('#ark-gardener-folder')!.closest('.ark-gardener-field') as HTMLElement).hidden,
      tag: !(container.querySelector('#ark-gardener-tag')!.closest('.ark-gardener-field') as HTMLElement).hidden,
    });
    const initial = panels();
    click(container.querySelector('.ark-gardener-entry[data-entry="tag"]'));
    const afterTag = panels();
    click(container.querySelector('.ark-gardener-entry[data-entry="folder"]'));
    const backToFolder = panels();

    expect(saveResult('gardener-view-entries', { initial, afterTag, backToFolder })).toEqual({
      initial: { folder: true, tag: false },
      afterTag: { folder: false, tag: true },
      backToFolder: { folder: true, tag: false },
    });
  });

  it('gives every button its box from our own rules, never from the host button', async () => {
    // DESIGN.md §4: Obsidian's `button:not(.clickable-icon)` outranks a bare class, so a button whose
    // rule declares only colour/border-color and expects a base rule to supply its box renders at the
    // host's 30px height with the host's padding and radius. `开始整理` did exactly that: it was the
    // one button on the page that did not join `ark-gardener-btn`, and the page's primary action is
    // the worst place for the defect. Asserted over the shipped CSS and the rendered tree, so a new
    // button that forgets the base class fails here too, not just this one.
    const h = harness(served(library));
    const container = await mounted(h);
    const rules = viewRules(container);

    // The property that identifies the defect: the host rule sets `padding` (and height) on every
    // button, so a rule of ours that never declares `padding` leaves the box to the host - which is
    // how `开始整理` rendered at 30px with the host's padding. Declaring `padding:0` counts: it is a
    // choice, not a fall-through. (Border-radius/font are deliberately not required: several buttons
    // legitimately reset themselves with `font:inherit` and no radius.)
    const boxless = [...container.querySelectorAll('button')]
      .filter(button => ![...button.classList]
        .filter(name => name.startsWith('ark-gardener-'))
        .some(name => declares(rules, name, 'padding')))
      .map(button => button.className);

    expect(saveResult('gardener-view-button-boxes', {
      runJoinsBase: container.querySelector('.ark-gardener-run')!.classList.contains('ark-gardener-btn'),
      boxless,
    })).toEqual({ runJoinsBase: true, boxless: [] });
  });

  it('never puts a card inside a card: one bordered box per region', async () => {
    // DESIGN.md §1: 禁止盒子里套盒子 - no nested cards, and 分组靠对齐与留白，不靠再加一层边框.
    // A "card" here is a box that declares its own visible border, fill, or both; a borderless,
    // transparent wrapper is grouping and is what the rule asks for. Form controls are not cards
    // (§1's subject is panels/cards, and a bordered button or input is not a nested panel), so the
    // walk skips them - which is also how the review separated `.ark-gardener-src` (a button) from
    // the list it sits in.
    const h = harness(served(withSuggestions));
    const container = await mounted(h);
    const rules = viewRules(container);

    const CONTROL = /^(BUTTON|INPUT|TEXTAREA|SELECT|LABEL)$/;
    const isCard = (node: Element): boolean => {
      if (CONTROL.test(node.tagName)) return false;
      const names = [...node.classList].filter(name => name.startsWith('ark-gardener-'));
      return names.some(name => {
        const style = styleOf(rules, name);
        const border = (style.border ?? '').trim();
        const bordered = border !== '' && !/\btransparent\b/.test(border) && !/^0\b/.test(border);
        const filled = [style.background, style['background-color']]
          .some(value => value !== undefined && value.trim() !== '' && !/\btransparent\b/.test(value));
        return bordered || filled;
      });
    };

    // Walk each card's subtree and record every card found below it (any depth, not only children:
    // a list inside a field inside a form is still nested).
    const nested: string[] = [];
    for (const card of [...container.querySelectorAll('*')].filter(isCard)) {
      for (const inner of [...card.querySelectorAll('*')].filter(isCard)) {
        nested.push(`${card.className} > ${inner.className}`);
      }
    }

    expect(saveResult('gardener-view-no-nested-cards', {
      // The material form and the hand-picked list it holds are the pair the review named.
      formIsCard: isCard(container.querySelector('.ark-gardener-form')!),
      sourcesIsCard: isCard(container.querySelector('.ark-gardener-sources')!),
      nested,
    })).toEqual({ formIsCard: true, sourcesIsCard: false, nested: [] });
  });

  it('cancels every transition under prefers-reduced-motion and animates named properties', async () => {
    // DESIGN.md §3: 动效只做出现/展开类微动效（150–250ms），prefers-reduced-motion 下全部取消.
    // Two halves, both from the shipped stylesheet: the escape exists and covers the whole view,
    // and no rule animates `all` (a shorthand that would also animate a future width/padding change,
    // which is not an appearance micro-animation).
    const h = harness(served(library));
    const container = await mounted(h);
    const css = container.querySelector('style')!.textContent!;

    // Both spellings a reader may use: `prefers-reduced-motion: reduce` and the older `:reduce`.
    const escape = css.match(/@media[^{]*prefers-reduced-motion\s*:\s*(?:reduce|no-preference)[^{]*\{([\s\S]*?)\n\}/);
    const escapeBody = escape ? escape[1]!.replace(/\s+/g, ' ').trim() : null;

    // `transition:all` anywhere is the shape the review flagged; name the properties instead.
    const animatesAll = [...css.matchAll(/(?:^|[{;\s])transition\s*:\s*([^;}]+)/g)]
      .map(match => match[1]!.trim())
      .filter(value => /^all\b/.test(value));

    expect(saveResult('gardener-view-reduced-motion', {
      hasEscape: escape !== null,
      // The escape must neutralise transitions for the view root and everything under it, or a
      // transition on a child still runs; `transition:none` (or 0s) is the only way to cancel it.
      coversRoot: escapeBody !== null && /\.ark-gardener-view\b/.test(escapeBody),
      coversDescendants: escapeBody !== null && /\*/.test(escapeBody),
      cancels: escapeBody !== null && /transition\s*:\s*none/.test(escapeBody),
      animatesAll,
    })).toEqual({
      hasEscape: true, coversRoot: true, coversDescendants: true, cancels: true, animatesAll: [],
    });
  });

  it('keeps every literal pixel on the 4px grid, and only as a layout measure', async () => {
    // DESIGN.md §2: 4px 栅格，无例外. The file's own comment claims its literal px are layout
    // measures only; this pins that claim instead of trusting it. `gap:2px` on the job row's stack
    // was the one violation (a *spacing* value, where --ark-space-1 exists), so spacing is checked
    // separately from the measures that are allowed to be 1px hairlines or round layout floors.
    const h = harness(served(library));
    const container = await mounted(h);
    // Strip comments first: prose in a comment ("... 30px") is not a declaration.
    const css = container.querySelector('style')!.textContent!.replace(/\/\*[\s\S]*?\*\//g, '');

    // Every `prop: … <n>px` in the sheet, as { property, value }.
    const literals = [...css.matchAll(/([\w-]+)\s*:\s*([^;{}]*)/g)]
      .flatMap(([, prop, body]) => [...body!.matchAll(/(\d+)px/g)]
        .map(([, digits]) => ({ property: prop!, value: Number(digits!) })));

    // Spacing properties must use a token; a literal here breaks the grid with no exception.
    const SPACING = ['gap', 'row-gap', 'column-gap', 'padding', 'margin'];
    const spacingViolations = literals
      .filter(item => SPACING.includes(item.property))
      .filter(item => item.value % 4 !== 0);

    // Everything else may be a layout measure, but still on the grid (1px hairlines are borders,
    // which are not spacing - they are excluded above and allowed to be 1). The 2px focus ring is
    // the documented outline exemption.
    const offGrid = literals
      .filter(item => item.property !== 'border' && item.property !== 'outline')
      .filter(item => !SPACING.includes(item.property))
      .filter(item => item.value % 4 !== 0 && item.value !== 1 && item.value !== 2);

    expect(saveResult('gardener-view-four-px-grid', {
      spacingViolations,
      offGrid,
    })).toEqual({ spacingViolations: [], offGrid: [] });
  });

  it('keeps a newer mount’s reveal handler when an older disposer runs', async () => {
    // `view.onReveal` is one slot. The shell disposes before mounting, so the ordinary path is fine,
    // but a second mount without the first disposer would have its handler wiped by the older one.
    const h = harness(served(library));
    await h.views.refresh();
    const view = h.views.views[0]!;

    const first = dom.window.document.createElement('div');
    dom.window.document.body.append(first);
    const disposeFirst = view.mount(first) || null;
    await vi.waitFor(() => expect(first.querySelectorAll('.ark-gardener-job').length).toBe(5));

    // Mount again without disposing: the newer mount owns the slot now.
    const second = dom.window.document.createElement('div');
    dom.window.document.body.append(second);
    disposeMount = view.mount(second) || null;
    await vi.waitFor(() => expect(second.querySelectorAll('.ark-gardener-job').length).toBe(5));

    // The stale disposer must not steal the live mount's reveal slot. Asserted through the public
    // path only: `registerView` spreads the view (`pluginViews.ts:179`), so the object this test
    // holds is the shell's copy - its `onReveal` is not the closure's slot, and reading it would
    // test the copy rather than the view. What matters is that a reveal still lands in the mount
    // that is up, which is exactly what a wiped slot would break.
    disposeFirst?.();
    view.reveal?.({ job: 'job-merged' });
    await vi.waitFor(() => expect(second.querySelector('.ark-gardener-job-on')).not.toBeNull());

    expect(saveResult('gardener-view-two-mounts', {
      // The newer mount is the one that opens, and the stale disposer did not unhook it.
      newerMountOpens: (second.querySelector('.ark-gardener-job-on .ark-gardener-status') as HTMLElement)?.textContent,
      staleMountStayedEmpty: first.querySelector('.ark-gardener-job-on') === null,
    })).toEqual({ newerMountOpens: '已完成', staleMountStayedEmpty: true });
  });
  it('does not claim the job vanished when the notice arrives before the list has loaded', async () => {
    // On the mount path `revealTarget` is consumed before `void load()` resolves, so `jobs` is []
    // at that moment. Painting the report then wrote "这个作业已不在列表里。" for one frame - the
    // opposite of the notice's promise - and if that load fails the false sentence stays for good.
    const h = harness(served(library));
    await h.views.refresh();
    const view = h.views.views[0]!;
    view.reveal?.({ job: 'job-reported' });   // revealed while unmounted, as the shell may do
    const container = dom.window.document.createElement('div');
    dom.window.document.body.append(container);
    disposeMount = view.mount(container) || null;

    // Read the pane synchronously, before the mount's load can paint: this is the frame in question.
    const immediately = container.querySelector('.ark-gardener-report')!.textContent;

    await vi.waitFor(() => expect(jobRows(container).length).toBe(5));
    await vi.waitFor(() =>
      expect(container.querySelector('.ark-gardener-report')!.textContent).toContain('整理/甲乙两篇的实证结论.md'));

    expect(saveResult('gardener-view-reveal-before-load', {
      // Nothing was asserted about a job the view had not fetched yet.
      wrongSentenceOnFirstFrame: (immediately ?? '').includes('这个作业已不在列表里'),
      // ...and once the list lands, the notice's promise is honoured.
      reportAfterLoad: container.querySelector('.ark-gardener-report')!.textContent!.includes('整理/甲乙两篇的实证结论.md'),
    })).toEqual({ wrongSentenceOnFirstFrame: false, reportAfterLoad: true });
  });

  it('submits a folder job and renders the running row with its status', async () => {
    const posted: Array<{ url: string; body: unknown }> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/jobs') && init?.method === 'POST') {
        posted.push({ url, body: JSON.parse(String(init.body)) });
        return new Response(JSON.stringify({ id: 'job-running', entry: 'folder', folder: '整理/',
          source_count: 1, sources: [], target: null }));
      }
      return new Response(JSON.stringify(library));
    });
    const container = await mounted(h);
    (container.querySelector('#ark-gardener-folder') as HTMLInputElement).value = '笔记';
    click(container.querySelector('.ark-gardener-run'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-submit', {
      body: posted[0]!.body,
      statusText: container.querySelector('.ark-gardener-status-running')?.textContent,
    })).toEqual({
      body: { entry: 'folder', folder: '笔记' },
      statusText: '运行中',
    });
  });

  it('sends the target note with the submission when the field is filled', async () => {
    const posted: Array<Record<string, unknown>> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/jobs') && init?.method === 'POST') {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ id: 'job-merged' }));
      }
      return new Response(JSON.stringify(library));
    });
    const container = await mounted(h);
    (container.querySelector('#ark-gardener-folder') as HTMLInputElement).value = '笔记';
    (container.querySelector('#ark-gardener-target') as HTMLInputElement).value = '整理/已有成熟笔记.md';
    click(container.querySelector('.ark-gardener-run'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-target', posted[0])).toEqual({
      entry: 'folder', folder: '笔记', target: '整理/已有成熟笔记.md',
    });
  });

  it('loads the note list and submits the hand-picked paths', async () => {
    const posted: Array<Record<string, unknown>> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/notes')) return new Response(JSON.stringify(notes));
      if (url.endsWith('/jobs') && init?.method === 'POST') {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ id: 'job-reported' }));
      }
      return new Response(JSON.stringify(library));
    });
    const container = await mounted(h);
    click(container.querySelector('.ark-gardener-entry[data-entry="paths"]'));
    click(container.querySelector('.ark-gardener-load'));
    await vi.waitFor(() => expect(container.querySelectorAll('.ark-gardener-source').length).toBe(2));
    const boxes = [...container.querySelectorAll('.ark-gardener-source input')] as HTMLInputElement[];
    boxes[0]!.click();
    boxes[1]!.click();
    click(container.querySelector('.ark-gardener-run'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-paths', {
      body: posted[0],
      selected: container.textContent!.includes('已选 2 / 2'),
      titles: [...container.querySelectorAll('.ark-gardener-source-title')].map(n => n.textContent),
    })).toEqual({
      body: { entry: 'paths', paths: ['笔记/甲.md', '笔记/乙.md'] },
      selected: true,
      titles: ['甲', '乙'],
    });
  });

  it('opens a candidate note in the vault from the pick list', async () => {
    const h = harness(async (url) => {
      if (url.endsWith('/notes')) return new Response(JSON.stringify(notes));
      return new Response(JSON.stringify(library));
    });
    const container = await mounted(h);
    click(container.querySelector('.ark-gardener-entry[data-entry="paths"]'));
    click(container.querySelector('.ark-gardener-load'));
    await vi.waitFor(() => expect(container.querySelectorAll('.ark-gardener-source').length).toBe(2));
    click(container.querySelector('.ark-gardener-source-pick'));

    expect(saveResult('gardener-view-open-candidate', h.openNote.mock.calls.map(call => call[0])))
      .toEqual(['笔记/甲.md']);
  });

  it('shows the parsed report: created notes with their sources, clickable to open', async () => {
    const h = harness(served(library));
    const container = await mounted(h);
    click(jobRows(container)[1]);
    // Wait inside the report section for the note link the report branch builds, and not on any
    // string or class the shell already carries: 整理报告 is in the static empty-state sentence
    // (选择一个作业查看整理报告。), and `.ark-gardener-report-title` is *also* the plan section's
    // heading (`view.js:418`), which renders at mount. Either target would return before the click's
    // repaint, so the wait could not fail for the reason it means to test.
    await vi.waitFor(() => expect(container.querySelector('.ark-gardener-report .ark-gardener-note-path')).not.toBeNull());

    const reportEl = container.querySelector('.ark-gardener-report')!;
    const path = reportEl.querySelector('.ark-gardener-note-path') as HTMLButtonElement;
    const sources = [...reportEl.querySelectorAll('.ark-gardener-src')].map(b => b.textContent);
    click(path);
    click(reportEl.querySelector('.ark-gardener-src'));

    expect(saveResult('gardener-view-report', {
      hasTitle: reportEl.querySelector('.ark-gardener-detail-title')?.textContent === '整理/甲乙两篇的实证结论.md',
      hasCreatedTag: reportEl.querySelector('.ark-gardener-note-tag')?.textContent === '新建',
      notePath: path.textContent,
      sources,
      openedNotes: h.openNote.mock.calls.map(call => call[0]),
      noDeletionUi: container.querySelectorAll('input[type="checkbox"]').length === 0,
    })).toEqual({
      hasTitle: true,
      hasCreatedTag: true,
      notePath: '整理/甲乙两篇的实证结论.md',
      sources: ['笔记/甲.md', '笔记/乙.md'],
      openedNotes: ['整理/甲乙两篇的实证结论.md', '笔记/甲.md'],
      noDeletionUi: true,
    });
  });

  it('shows a merged target under 修改 and not under 新建', async () => {
    const h = harness(served(library));
    const container = await mounted(h);
    click(jobRows(container)[2]);
    await vi.waitFor(() =>
      expect(container.querySelector('.ark-gardener-report .ark-gardener-note-tag')?.textContent).toBe('修改'));

    // Scope the group assertions to the report section: the static form hints mention
    // 新建/并入 too, so a whole-container substring test would pass for the wrong reason.
    const reportEl = container.querySelector('.ark-gardener-report')!;
    const tags = [...reportEl.querySelectorAll('.ark-gardener-note-tag')].map(n => n.textContent);
    expect(saveResult('gardener-view-merged', {
      hasModified: tags.includes('修改'),
      hasCreated: tags.includes('新建'),
      notePath: (reportEl.querySelector('.ark-gardener-note-path') as HTMLButtonElement).textContent,
      subject: (jobRows(container)[2]!.querySelector('.ark-gardener-job-title') as HTMLElement).textContent,
    })).toEqual({
      hasModified: true,
      hasCreated: false,
      notePath: '整理/已有成熟笔记.md',
      subject: '并入 整理/已有成熟笔记.md',
    });
  });

  it('says the report is invalid and offers nothing to act on', async () => {
    const h = harness(served(library));
    const container = await mounted(h);
    click(jobRows(container)[3]);
    await vi.waitFor(() => expect(container.textContent).toContain('报告格式无效'));

    expect(saveResult('gardener-view-invalid', {
      sentence: container.querySelector('.ark-gardener-invalid')?.textContent,
      rawShown: container.querySelector('.ark-gardener-raw')?.textContent,
      // the spec's hard rule: an unusable report means no deletion option at all
      noCheckboxes: container.querySelectorAll('input[type="checkbox"]').length === 0,
      noDeleteButton: [...container.querySelectorAll('button')]
        .every(button => !String(button.textContent).includes('删除')),
    })).toEqual({
      sentence: '报告格式无效，删除建议不可执行',
      rawShown: '我整理了一下，但忘了附报告。',
      noCheckboxes: true,
      noDeleteButton: true,
    });
  });

  it('shows the failure reason, and a queued job says it is waiting', async () => {
    const h = harness(served({ folder: '整理/', jobs: [failed] }));
    const container = await mounted(h);
    click(jobRows(container)[0]);
    await vi.waitFor(() => expect(container.textContent).toContain('503'));

    disposeMount?.();
    disposeMount = null;
    dom.window.document.body.replaceChildren();
    const queued = { ...running, id: 'job-queued', status: 'queued', started_at: null };
    const h2 = harness(served({ folder: '整理/', jobs: [queued] }));
    const container2 = await mounted(h2);
    click(jobRows(container2)[0]);
    // Scoped to the report section: 排队中 is also the static STATUS_TEXT.queued label
    // (`view.js:167`), and `.ark-gardener-progress` is also the plan section's in-progress line
    // (`view.js:876`), which renders at mount. Either one satisfied a whole-container wait before the
    // click's repaint, so the wait could not fail for the reason it means to test.
    await vi.waitFor(() =>
      expect(container2.querySelector('.ark-gardener-report .ark-gardener-progress')).not.toBeNull());

    expect(saveResult('gardener-view-states', {
      failedReason: container.querySelector('.ark-gardener-failed')?.textContent,
      queuedText: container2.querySelector('.ark-gardener-progress')?.textContent,
    })).toEqual({
      failedReason: 'model 调用失败：503',
      queuedText: '作业已排队，轮到时开始整理。',
    });
  });

  it('renders an interrupted job as the fifth state rather than dropping it', async () => {
    // Ticket 03's `interrupted`: the service restart killed a running job. It is terminal, and
    // the page must show it (and its reason) instead of leaving a job that never finishes.
    const interrupted = {
      ...failed, id: 'job-interrupted', status: 'interrupted',
      error: '服务重启，作业被中断（原状态 running）',
    };
    const h = harness(served({ folder: '整理/', jobs: [interrupted] }));
    const container = await mounted(h);
    click(jobRows(container)[0]);
    await vi.waitFor(() => expect(container.textContent).toContain('服务重启'));

    expect(saveResult('gardener-view-interrupted', {
      statusText: container.querySelector('.ark-gardener-status-interrupted')?.textContent,
      reasonShown: container.textContent!.includes('服务重启，作业被中断'),
      rows: jobRows(container).length,
    })).toEqual({ statusText: '已中断', reasonShown: true, rows: 1 });
  });

  it('shows the server refusal verbatim when a submission is rejected', async () => {
    const h = harness(async (url, init) => {
      if (url.endsWith('/jobs') && init?.method === 'POST') {
        return new Response(JSON.stringify({ error: '目录 空目录/ 下没有找到可整理的来源笔记，请换一个目录或标签' }),
          { status: 400 });
      }
      return new Response(JSON.stringify({ folder: '整理/', jobs: [] }));
    });
    const container = await mounted(h);
    (container.querySelector('#ark-gardener-folder') as HTMLInputElement).value = '空目录/';
    click(container.querySelector('.ark-gardener-run'));
    await vi.waitFor(() => expect(container.textContent).toContain('提交失败'));

    expect(saveResult('gardener-view-refusal', {
      problem: container.querySelector('.ark-gardener-problem')?.textContent,
      listStillEmpty: container.textContent!.includes('还没有整理作业'),
    })).toEqual({
      problem: '提交失败：目录 空目录/ 下没有找到可整理的来源笔记，请换一个目录或标签 (HTTP 400)',
      listStillEmpty: true,
    });
  });

  it('shows each row’s model usage, so a run’s cost is readable without opening it', async () => {
    const h = harness(served(library));
    const container = await mounted(h);
    const subs = [...container.querySelectorAll('.ark-gardener-job-sub')].map(node => node.textContent);

    // `reported` spent 10 in / 5 out, `merged` 8 in / 4 out, `invalidReport` 3 in / 2 out, and
    // the running job and the failed one have spent nothing yet - zero renders no suffix.
    expect(saveResult('gardener-view-usage', {
      reported: subs[1],
      running: subs[0],
      hasUsagePerRow: subs.filter(text => String(text).includes('入 /')).length,
    })).toEqual({
      reported: '整理· 12-01 09:00 · 10 入 / 5 出',
      running: '整理· 12-01 10:00',
      hasUsagePerRow: 3,
    });
  });

  it('shows the failure reason on the row and the 预算用尽 sentence verbatim', async () => {
    const budget = {
      ...failed, id: 'job-budget', entry: 'paths', material: null, source_count: 1,
      error: '预算用尽，作业以失败结束：当天的模型预算已用完，明天再跑或调高 [budget.agent] daily_tokens'
        + '（Daily token limit reached (500/1)）',
    };
    const h = harness(served({ folder: '整理/', jobs: [budget] }));
    const container = await mounted(h);

    expect(saveResult('gardener-view-budget', {
      rowReason: container.querySelector('.ark-gardener-job-reason')?.textContent,
      saysBudget: container.textContent!.includes('预算用尽'),
    })).toEqual({ rowReason: budget.error, saysBudget: true });
  });

  it('offers 重跑 on failed and interrupted rows only, and adds the new job on click', async () => {
    const interrupted = {
      ...failed, id: 'job-interrupted', status: 'interrupted',
      error: '服务重启，作业被中断（原状态 running）',
    };
    const rerunJob = {
      ...failed, id: 'job-rerun', status: 'running', error: null, sources: failed.sources,
      created_at: '2026-12-01T11:00:00+08:00',
    };
    const posted: string[] = [];
    let submitted = false;
    const h = harness(async (url, init) => {
      if (init?.method === 'POST' && url.includes('/rerun')) {
        posted.push(url);
        submitted = true;
        return new Response(JSON.stringify({ id: 'job-rerun' }));
      }
      const jobs = [...library.jobs, interrupted, ...(submitted ? [rerunJob] : [])];
      return new Response(JSON.stringify({ folder: '整理/', jobs }));
    });
    const container = await mounted(h);
    const buttons = [...container.querySelectorAll('.ark-gardener-rerun')];
    const rowsWithButton = buttons.map(button =>
      (button.closest('.ark-gardener-job-row')!.querySelector('.ark-gardener-status') as HTMLElement).textContent);

    click(buttons[0]);
    await vi.waitFor(() => expect(posted.length).toBe(1));
    // A rerun opens on the new run's report, which needs the list to be re-read first.
    await vi.waitFor(() => expect(container.querySelector('.ark-gardener-job-on')).not.toBeNull());

    expect(saveResult('gardener-view-rerun', {
      offeredOn: rowsWithButton,
      url: posted[0],
      openedRowStatus: (container.querySelector('.ark-gardener-job-on .ark-gardener-status') as HTMLElement).textContent,
      // `succeeded` and the running job never offer it
      allButtons: buttons.length,
    })).toEqual({
      offeredOn: ['失败', '已中断'],
      url: 'http://localhost:8650/v1/plugins/gardener/jobs/job-failed/rerun',
      openedRowStatus: '运行中',
      allButtons: 2,
    });
  });

  it('shows each rerun refusal as the reason in the user’s words', async () => {
    const reasons = {
      'job-failed': 'job job-failed already succeeded: its writes are one committed snapshot, so there is nothing to rerun - submit a new job instead',
    };
    const h = harness(async (url, init) => {
      if (init?.method === 'POST' && url.includes('/rerun')) {
        const id = url.split('/jobs/')[1]!.replace('/rerun', '');
        return new Response(JSON.stringify({ error: reasons[id as keyof typeof reasons] }), { status: 400 });
      }
      return new Response(JSON.stringify({ folder: '整理/', jobs: [failed] }));
    });
    const container = await mounted(h);
    click(container.querySelector('.ark-gardener-rerun'));
    await vi.waitFor(() => expect(container.querySelector('.ark-gardener-problem')?.textContent).toContain('重跑失败'));

    // The route's own English reason is mapped to the user's words; the HTTP suffix the shell
    // appends is dropped with it, because the status is not the interesting part here.
    expect(saveResult('gardener-view-rerun-refusal', {
      problem: container.querySelector('.ark-gardener-problem')?.textContent,
      stillOneRow: jobRows(container).length,
    })).toEqual({
      problem: '重跑失败：这个作业已经成功，没有可重跑的',
      stillOneRow: 1,
    });
  });

  it('opens the report of the job a routed notification names, before or after the mount', async () => {
    const h = harness(served(library));
    await h.views.refresh();
    const view = h.views.views[0]!;

    // The shell's order: the tab is switched (mount happens), then the view is revealed.
    const container = dom.window.document.createElement('div');
    dom.window.document.body.append(container);
    disposeMount = view.mount(container) || null;
    await vi.waitFor(() => expect(container.querySelectorAll('.ark-gardener-job').length).toBe(5));
    view.reveal?.({ job: 'job-merged' });
    await vi.waitFor(() => expect(container.querySelector('.ark-gardener-job-on')).not.toBeNull());

    const reportText = container.querySelector('.ark-gardener-report')!.textContent!;
    const afterMount = {
      pickedStatus: (container.querySelector('.ark-gardener-job-on .ark-gardener-status') as HTMLElement).textContent,
      reportForThatJob: reportText.includes('整理/已有成熟笔记.md'),
    };

    // The other order: the reveal arrives while the view is unmounted (the shell had not
    // switched to it yet), and the mount that follows opens where the notice pointed.
    disposeMount?.();
    disposeMount = null;
    dom.window.document.body.replaceChildren();
    view.reveal?.({ job: 'job-failed' });
    const second = dom.window.document.createElement('div');
    dom.window.document.body.append(second);
    disposeMount = view.mount(second) || null;
    await vi.waitFor(() => expect(second.querySelectorAll('.ark-gardener-job').length).toBe(5));
    await vi.waitFor(() => expect(second.querySelector('.ark-gardener-job-on')).not.toBeNull());

    expect(saveResult('gardener-view-reveal', {
      afterMount,
      beforeMount: {
        pickedStatus: (second.querySelector('.ark-gardener-job-on .ark-gardener-status') as HTMLElement).textContent,
        reportForThatJob: second.querySelector('.ark-gardener-report')!.textContent!.includes('model 调用失败：503'),
      },
    })).toEqual({
      afterMount: { pickedStatus: '已完成', reportForThatJob: true },
      beforeMount: { pickedStatus: '失败', reportForThatJob: true },
    });
  });

  it('a notice routed to a plan job repaints the plan region, not only the report', async () => {
    // Two finished plans plus a synthesize report. The newest plan is the one the plan region
    // shows by default (`visiblePlan` falls back to the first `kind === 'plan'` in the list), so a
    // notice pointing at the *older* plan can only be honoured if `revealJob` repaints the plan
    // region - painting only the report and the job list leaves the section showing the other
    // plan, which is what the notice's promise ("open the page at that job's report") forbids.
    const olderPlan = { ...planned, id: 'job-plan-older', scope: 'topic', text: '旧主题',
      clusters: [{ name: '旧主题的簇', description: '上一次规划的结果。', notes: ['笔记/甲.md'] }] };
    const newerPlan = { ...planned, id: 'job-plan-newer', scope: 'vault',
      clusters: [{ name: '最新规划的簇', description: '较新的结果。', notes: ['笔记/乙.md'] }] };
    // Newest first, the order `/jobs` answers in and the order `visiblePlan` falls back through.
    const h = harness(served({ folder: '整理/', jobs: [newerPlan, olderPlan, reported] }));
    await h.views.refresh();
    const view = h.views.views[0]!;

    const container = dom.window.document.createElement('div');
    dom.window.document.body.append(container);
    disposeMount = view.mount(container) || null;
    await vi.waitFor(() => expect(jobRows(container).length).toBe(3));

    const planNames = () => [...container.querySelectorAll('.ark-gardener-plan .ark-gardener-cluster-name')]
      .map(node => node.textContent);
    const beforeReveal = planNames();
    view.reveal?.({ job: 'job-plan-older' });
    await vi.waitFor(() => expect(planNames()).toContain('旧主题的簇'));

    expect(saveResult('gardener-view-reveal-plan', {
      beforeReveal,
      afterReveal: planNames(),
      pickedStatus: (container.querySelector('.ark-gardener-job-on .ark-gardener-status') as HTMLElement).textContent,
      hasTopicMeta: (container.querySelector('.ark-gardener-plan .ark-gardener-detail-meta')?.textContent ?? '')
        .includes('主题 · 旧主题'),
    })).toEqual({
      beforeReveal: [],
      afterReveal: ['旧主题的簇'],
      pickedStatus: '已完成',
      hasTopicMeta: true,
    });
  });

  it('does not poll once every job is settled, and stops everything on dispose', async () => {    const h = harness(served({ folder: '整理/', jobs: [reported] }));
    const container = await mounted(h);
    const callsAfterMount = h.fetcher.mock.calls.length;
    // A settled job arms no poll: the page's only requests are the ones the mount made.
    await new Promise(resolve => setTimeout(resolve, 60));
    const polledWhileSettled = h.fetcher.mock.calls.length > callsAfterMount;

    disposeMount?.();
    disposeMount = null;
    expect(saveResult('gardener-view-dispose', {
      polledWhileSettled,
      rootClassRemoved: container.classList.contains('ark-gardener-view'),
    })).toEqual({ polledWhileSettled: false, rootClassRemoved: false });
  });

  /* --------------------------------------------------- ticket 06: plan and confirm ---
     Every assertion below is scoped to `.ark-gardener-plan` (the section only `renderPlan`
     writes), because the form's static hint also says 主题簇 and a whole-container substring test
     would pass for the wrong reason. */

  const planSection = (container: HTMLElement) => container.querySelector('.ark-gardener-plan')!;
  const clusters = (container: HTMLElement) =>
    [...planSection(container).querySelectorAll('.ark-gardener-cluster')];
  const clusterBoxes = (container: HTMLElement, index: number) =>
    [...clusters(container)[index]!.querySelectorAll('input[type="checkbox"]')] as HTMLInputElement[];

  it('the topic box submits a plan job with the topic text', async () => {
    const posted: Array<{ url: string; body: object }> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/plan') && init?.method === 'POST') {
        posted.push({ url, body: JSON.parse(String(init.body)) });
        return new Response(JSON.stringify({ id: 'job-plan-topic', scope: 'topic',
          text: '结合库内笔记写一份记忆方向的学习计划', candidate_count: 2 }));
      }
      return new Response(JSON.stringify({ folder: '整理/', jobs: [reported] }));
    });
    const container = await mounted(h);
    (container.querySelector('#ark-gardener-plan-text') as HTMLInputElement).value =
      '结合库内笔记写一份记忆方向的学习计划';
    click(container.querySelector('.ark-gardener-plan-run'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-plan-topic', posted[0]!.body)).toEqual({
      scope: 'topic', text: '结合库内笔记写一份记忆方向的学习计划',
    });
  });

  it('the 全库规划 button submits a plan job with vault scope', async () => {
    const posted: Array<{ url: string; body: object }> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/plan') && init?.method === 'POST') {
        posted.push({ url, body: JSON.parse(String(init.body)) });
        return new Response(JSON.stringify({ id: 'job-plan', scope: 'vault', candidate_count: 4 }));
      }
      return new Response(JSON.stringify({ folder: '整理/', jobs: [reported] }));
    });
    const container = await mounted(h);
    // A text left in the box must not be sent by the vault button: the scope decides the body.
    (container.querySelector('#ark-gardener-plan-text') as HTMLInputElement).value = '不该带上的主题';
    click(container.querySelector('.ark-gardener-plan-vault'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-plan-vault', posted[0]!.body)).toEqual({ scope: 'vault' });
  });

  it('renders a finished plan as clusters with name, description and checkable notes', async () => {
    const h = harness(served({ folder: '整理/', jobs: [planned] }));
    const container = await mounted(h);
    click(jobRows(container)[0]);

    await vi.waitFor(() => expect(clusters(container).length).toBe(2));
    const rows = clusters(container);
    const names = rows.map(row => (row.querySelector('.ark-gardener-cluster-name') as HTMLElement).textContent);
    const descriptions = rows.map(
      row => (row.querySelector('.ark-gardener-cluster-desc') as HTMLElement).textContent,
    );

    expect(saveResult('gardener-view-plan-clusters', {
      names,
      descriptions,
      firstNotes: clusterBoxes(container, 0).map(box => box.checked),
      firstPaths: [...rows[0]!.querySelectorAll('.ark-gardener-source-path')].map(n => n.textContent),
      // The plan job has no report: selecting the plan in the job list hides the report pane.
      reportSectionHidden: (container.querySelector('.ark-gardener-report') as HTMLElement).hidden,
      hasConfirm: rows.every(row => row.querySelector('.ark-gardener-cluster-keep') !== null),
      hasDiscard: rows.every(row => row.querySelector('.ark-gardener-cluster-drop') !== null),
    })).toEqual({
      names: ['甲乙两篇的实证结论', '学习笔记的整理'],
      descriptions: [
        '两篇都在同一周记了结论，可以合成一篇带出处的实证综述。',
        '单独一篇学习记录，够独立成文。',
      ],
      firstNotes: [true, true],
      firstPaths: ['笔记/甲.md', '笔记/乙.md'],
      reportSectionHidden: true,
      hasConfirm: true,
      hasDiscard: true,
    });
  });

  it('keeps a half-typed cluster path across a poll instead of clearing the field', async () => {
    // Same class as the deletion ticks: the field is re-created by every `renderPlan()`, so without
    // closure state a poll landing mid-typing silently empties what the user was writing.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const queuedElsewhere = { ...running, id: 'job-queued', status: 'queued', started_at: null };
    let loads = 0;
    const h = harness(async url => {
      if (url.endsWith('/jobs')) {
        loads += 1;
        return new Response(JSON.stringify({ folder: '整理/', jobs: [planned, queuedElsewhere] }));
      }
      throw Error(url);
    });
    const container = await mounted(h);
    click(jobRows(container)[0]);
    await vi.waitFor(() => expect(clusters(container).length).toBe(2));

    const addInput = () => clusters(container)[0]!.querySelector('.ark-gardener-input') as HTMLInputElement;
    addInput().value = '整理/还没写完的笔记';
    addInput().dispatchEvent(new dom.window.Event('input', { bubbles: true }));

    // Wait for the *repaint*, not for the request: `loads` counts requests, which happen before the
    // render, so waiting on it alone would leave the assertion reading the pre-poll DOM (the same
    // vacuous-wait trap the review found in two other tests). Node identity is the real signal.
    const nodeBefore = addInput();
    const loadsBefore = loads;
    vi.advanceTimersByTime(4000);
    await vi.waitFor(() => expect(loads).toBeGreaterThan(loadsBefore));
    await vi.waitFor(() => expect(addInput()).not.toBe(nodeBefore));

    expect(saveResult('gardener-view-cluster-draft-survives-poll', {
      repainted: addInput() !== nodeBefore,
      afterPoll: addInput().value,
    })).toEqual({ repainted: true, afterPoll: '整理/还没写完的笔记' });
  });

  it('confirming one cluster submits a synthesize with only the checked paths', async () => {
    const posted: Array<Record<string, unknown>> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/confirm') && init?.method === 'POST') {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ id: 'job-reported', cluster: '甲乙两篇的实证结论',
          source_count: 1, sources: [] }));
      }
      return new Response(JSON.stringify({ folder: '整理/', jobs: [planned] }));
    });
    const container = await mounted(h);
    click(jobRows(container)[0]);
    await vi.waitFor(() => expect(clusters(container).length).toBe(2));

    // Untick the second note, then confirm the first cluster.
    clusterBoxes(container, 0)[1]!.click();
    click(clusters(container)[0]!.querySelector('.ark-gardener-cluster-keep'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-cluster-confirm', posted[0])).toEqual({
      cluster: '甲乙两篇的实证结论',
      text: null,
      paths: ['笔记/甲.md'],
    });
  });

  it('a note added to a cluster is sent with the confirmation', async () => {
    const posted: Array<Record<string, unknown>> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/confirm') && init?.method === 'POST') {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ id: 'job-reported' }));
      }
      return new Response(JSON.stringify({ folder: '整理/', jobs: [plannedTopic] }));
    });
    const container = await mounted(h);
    click(jobRows(container)[0]);
    await vi.waitFor(() => expect(clusters(container).length).toBe(1));

    const addInput = clusters(container)[0]!.querySelector('.ark-gardener-input') as HTMLInputElement;
    addInput.value = '整理/已有成熟笔记.md';
    click(clusters(container)[0]!.querySelector('.ark-gardener-cluster-add'));
    await vi.waitFor(() =>
      expect([...clusters(container)[0]!.querySelectorAll('.ark-gardener-source-path')].length).toBe(2));
    click(clusters(container)[0]!.querySelector('.ark-gardener-cluster-keep'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-cluster-add', posted[0])).toEqual({
      cluster: '关于 Agent 记忆的资料',
      // The topic text rides along: the synthesize prompt says which question the cluster answers.
      text: '结合库内笔记写一份记忆方向的学习计划',
      paths: ['笔记/甲.md', '整理/已有成熟笔记.md'],
    });
  });

  it('confirming two clusters submits two independent jobs', async () => {
    const posted: Array<Record<string, unknown>> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/confirm') && init?.method === 'POST') {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ id: `job-${posted.length}` }));
      }
      return new Response(JSON.stringify({ folder: '整理/', jobs: [planned] }));
    });
    const container = await mounted(h);
    click(jobRows(container)[0]);
    await vi.waitFor(() => expect(clusters(container).length).toBe(2));

    click(clusters(container)[0]!.querySelector('.ark-gardener-cluster-keep'));
    await vi.waitFor(() => expect(posted.length).toBe(1));
    // The confirmed cluster leaves the list on the next render, so the second click can only hit
    // the other one - which is what makes "two confirmations, two jobs" a statement about the
    // page the user is clicking, not about the array index the test happens to pass.
    await vi.waitFor(() => expect(clusters(container).length).toBe(1));
    const afterFirst = clusters(container).length;
    click(clusters(container)[0]!.querySelector('.ark-gardener-cluster-keep'));
    await vi.waitFor(() => expect(posted.length).toBe(2));

    expect(saveResult('gardener-view-cluster-batch', {
      clusters: posted.map(body => body.cluster),
      paths: posted.map(body => body.paths),
      remainingAfterFirst: afterFirst,
    })).toEqual({
      clusters: ['甲乙两篇的实证结论', '学习笔记的整理'],
      paths: [['笔记/甲.md', '笔记/乙.md'], ['笔记/乙.md']],
      // The confirmed cluster leaves the list, so the next click can only hit the other one.
      remainingAfterFirst: 1,
    });
  });

  it('discarding a cluster removes it and submits nothing', async () => {
    const posted: Array<Record<string, unknown>> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/confirm') && init?.method === 'POST') {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ id: 'job-x' }));
      }
      return new Response(JSON.stringify({ folder: '整理/', jobs: [planned] }));
    });
    const container = await mounted(h);
    click(jobRows(container)[0]);
    await vi.waitFor(() => expect(clusters(container).length).toBe(2));

    click(clusters(container)[0]!.querySelector('.ark-gardener-cluster-drop'));
    await vi.waitFor(() => expect(clusters(container).length).toBe(1));

    expect(saveResult('gardener-view-cluster-discard', {
      remaining: clusters(container).map(
        row => (row.querySelector('.ark-gardener-cluster-name') as HTMLElement).textContent,
      ),
      posted: posted.length,
    })).toEqual({ remaining: ['学习笔记的整理'], posted: 0 });
  });

  it('an unusable plan shows its raw text and offers no confirm path', async () => {
    const h = harness(served({ folder: '整理/', jobs: [brokenPlan] }));
    const container = await mounted(h);
    click(jobRows(container)[0]);
    const section = planSection(container);
    await vi.waitFor(() => expect(section.querySelector('.ark-gardener-invalid')).not.toBeNull());

    expect(saveResult('gardener-view-plan-invalid', {
      sentence: section.querySelector('.ark-gardener-invalid')?.textContent,
      raw: section.querySelector('.ark-gardener-raw')?.textContent,
      // The hard rule: no checkbox and no confirm/discard button anywhere in the plan section.
      boxes: section.querySelectorAll('input[type="checkbox"]').length,
      confirmButtons: [...section.querySelectorAll('button')]
        .filter(button => String(button.textContent).includes('确认')).length,
      discardButtons: [...section.querySelectorAll('button')]
        .filter(button => String(button.textContent).includes('丢弃')).length,
      clustersRendered: section.querySelectorAll('.ark-gardener-cluster').length,
    })).toEqual({
      sentence: '规划格式无效，没有可确认的主题簇',
      raw: '我规划了一下，但忘了附代码块。',
      boxes: 0,
      confirmButtons: 0,
      discardButtons: 0,
      clustersRendered: 0,
    });
  });

  it('a queued plan says it is planning and writes nothing yet', async () => {
    const queued = { ...planned, id: 'job-plan-queued', status: 'queued', started_at: null,
      clusters: [], plan_is_valid: false, cluster_count: 0, result_text: '' };
    const h = harness(served({ folder: '整理/', jobs: [queued] }));
    const container = await mounted(h);
    click(jobRows(container)[0]);
    const section = planSection(container);
    await vi.waitFor(() => expect(section.querySelector('.ark-gardener-progress')).not.toBeNull());

    expect(saveResult('gardener-view-plan-queued', {
      progress: section.querySelector('.ark-gardener-progress')?.textContent,
      boxes: section.querySelectorAll('input[type="checkbox"]').length,
    })).toEqual({
      progress: '规划已排队，轮到时开始。',
      boxes: 0,
    });
  });
});

// ---------------------------------------------- ticket 05: the deletion suggestions
//
// Every assertion below is scoped to `.ark-gardener-deletions` or `.ark-gardener-invalid-report`,
// never to `container.textContent`: the static form hints mention deletion-adjacent words, so a
// whole-container substring check passes for the wrong reason (ticket 04 hit that twice).

describe('the gardener workbench deletion suggestions', () => {
  /** Open one job's report and wait for the pane class the branch under test writes. */
  async function openReport(h: ReturnType<typeof harness>, index = 0, pane = '.ark-gardener-deletions') {
    const container = await mounted(h);
    click(jobRows(container)[index]);
    await vi.waitFor(() => expect(container.querySelector(pane)).not.toBeNull());
    return container;
  }

  it('renders each suggestion with its source, absorber and reason, and one checkbox', async () => {
    const h = harness(served(withSuggestions));
    const container = await openReport(h);
    const pane = container.querySelector('.ark-gardener-deletions') as HTMLElement;

    expect(saveResult('gardener-view-deletions', {
      sources: [...pane.querySelectorAll('.ark-gardener-note-path')].map(n => n.textContent),
      absorbers: [...pane.querySelectorAll('.ark-gardener-absorber')].map(n => n.textContent),
      reasons: [...pane.querySelectorAll('.ark-gardener-deletion-reason')].map(n => n.textContent),
      // the checkbox is the only input the deletion pane may own, and each row has exactly one
      checkboxes: pane.querySelectorAll('input[type="checkbox"]').length,
      executeLabel: (pane.querySelector('.ark-gardener-delete-run') as HTMLButtonElement)?.textContent,
      executeDisabledUntilTicked: (pane.querySelector('.ark-gardener-delete-run') as HTMLButtonElement)?.disabled,
    })).toEqual({
      sources: ['笔记/甲.md', '笔记/乙.md'],
      absorbers: ['→ 并入 整理/甲乙两篇的实证结论.md', '→ 并入 整理/甲乙两篇的实证结论.md'],
      reasons: ['结论已全部并入该笔记', '结论已全部并入该笔记'],
      checkboxes: 2,
      executeLabel: '执行删除',
      executeDisabledUntilTicked: true,
    });
  });

  it('posts exactly the ticked paths to /delete and nothing for the unticked ones', async () => {
    const posted: Array<{ url: string; body: { job: string; selected: string[] } }> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/delete') && init?.method === 'POST') {
        posted.push({ url, body: JSON.parse(String(init.body)) });
        return new Response(JSON.stringify({ job: 'job-deletions', executed: true }));
      }
      return new Response(JSON.stringify(withSuggestions));
    });
    const container = await openReport(h);
    const pane = container.querySelector('.ark-gardener-deletions') as HTMLElement;
    const boxes = [...pane.querySelectorAll('input[type="checkbox"]')] as HTMLInputElement[];
    boxes[0]!.click();
    await vi.waitFor(() => expect((pane.querySelector('.ark-gardener-delete-run') as HTMLButtonElement).disabled).toBe(false));
    click(pane.querySelector('.ark-gardener-delete-run'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-delete-request', posted[0]!.body)).toEqual({
      job: 'job-deletions',
      selected: ['笔记/甲.md'],
    });
  });

  it('shows 已删除 / 未选 per suggestion once an execution is recorded, with no checkbox left', async () => {
    const h = harness(served(withSuggestions));
    const container = await openReport(h, 1);
    const pane = container.querySelector('.ark-gardener-deletions') as HTMLElement;

    expect(saveResult('gardener-view-deletion-outcomes', {
      outcomes: [...pane.querySelectorAll('.ark-gardener-outcome')].map(n => n.textContent),
      // a decided row is a fact, so there is nothing left to tick and no way to click again
      checkboxes: pane.querySelectorAll('input[type="checkbox"]').length,
      hasExecute: pane.querySelector('.ark-gardener-delete-run') !== null,
    })).toEqual({
      outcomes: ['已删除', '未选'],
      checkboxes: 0,
      hasExecute: false,
    });
  });

  it('shows the pinned sentence and the raw answer with no checkbox at all when the report is invalid', async () => {
    const h = harness(served(library));
    const container = await openReport(h, 3, '.ark-gardener-invalid-report');
    const pane = container.querySelector('.ark-gardener-invalid-report') as HTMLElement;

    expect(saveResult('gardener-view-invalid-no-checkbox', {
      sentence: pane.querySelector('.ark-gardener-invalid')?.textContent,
      raw: pane.querySelector('.ark-gardener-raw')?.textContent,
      // Structural, not incidental: the invalid branch builds this subtree and returns it, so
      // there is no deletion pane for a checkbox to appear in.
      noDeletionPane: container.querySelector('.ark-gardener-deletions') === null,
      noCheckboxesAnywhere: container.querySelectorAll('input[type="checkbox"]').length === 0,
      noExecuteButton: [...container.querySelectorAll('button')]
        .every(button => !String(button.textContent).includes('执行删除')),
    })).toEqual({
      sentence: '报告格式无效，删除建议不可执行',
      raw: '我整理了一下，但忘了附报告。',
      noDeletionPane: true,
      noCheckboxesAnywhere: true,
      noExecuteButton: true,
    });
  });

  it('opens the source and the absorbing mature note from a suggestion row', async () => {
    const h = harness(served(withSuggestions));
    const container = await openReport(h);
    const pane = container.querySelector('.ark-gardener-deletions') as HTMLElement;
    click(pane.querySelector('.ark-gardener-note-path'));
    click(pane.querySelector('.ark-gardener-absorber'));

    expect(saveResult('gardener-view-deletion-open', h.openNote.mock.calls.map(call => call[0])))
      .toEqual(['笔记/甲.md', '整理/甲乙两篇的实证结论.md']);
  });

  it('keeps the ticked deletion rows across a poll, so a refresh cannot undo a decision', async () => {
    // Story 34: 删除始终是我的决定. The tick is a safety decision, so a background repaint must not
    // silently discard it - the exact failure the file already avoids for cluster edits
    // (`clusterDrops` / `clusterAdds` keep the user's edit outside the DOM for this reason).
    // The bug: the checkboxes lived in a Map local to one `renderDeletions` call, and the 4 s poll
    // re-runs `renderReport()` whenever any job is queued/running.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    // A second job is queued, which is what arms the poll while the report is open.
    const queuedElsewhere = { ...running, id: 'job-queued', status: 'queued', started_at: null };
    let loads = 0;
    const h = harness(async url => {
      if (url.endsWith('/jobs')) {
        loads += 1;
        // The report job's record is unchanged by the poll: only its re-render is the hazard.
        return new Response(JSON.stringify({
          folder: '整理/', jobs: [withDeletions, executed, queuedElsewhere],
        }));
      }
      throw Error(url);
    });
    const container = await mounted(h);
    click(jobRows(container)[0]);
    await vi.waitFor(() => expect(container.querySelector('.ark-gardener-deletions')).not.toBeNull());

    const boxesNow = () => [...container.querySelectorAll('.ark-gardener-deletions input[type="checkbox"]')] as HTMLInputElement[];
    boxesNow()[0]!.click();
    const beforePoll = {
      ticked: boxesNow().map(box => box.checked),
      executeEnabled: !(container.querySelector('.ark-gardener-delete-run') as HTMLButtonElement).disabled,
    };
    expect(beforePoll).toEqual({ ticked: [true, false], executeEnabled: true });

    // Let the 4 s poll fire and land.
    const paneBefore = container.querySelector('.ark-gardener-deletions');
    const loadsBefore = loads;
    vi.advanceTimersByTime(4000);
    await vi.waitFor(() => expect(loads).toBeGreaterThan(loadsBefore));
    await vi.waitFor(() =>
      expect(container.querySelector('.ark-gardener-deletions')).not.toBe(paneBefore));

    expect(saveResult('gardener-view-deletion-tick-survives-poll', {
      beforePoll,
      // The pane is a *fresh* node after the poll, so these are the re-created checkboxes.
      afterPoll: {
        ticked: boxesNow().map(box => box.checked),
        executeEnabled: !(container.querySelector('.ark-gardener-delete-run') as HTMLButtonElement).disabled,
      },
      // Proof the assertion is about a real repaint and not a no-op: the pane node was replaced.
      paneRebuilt: container.querySelector('.ark-gardener-deletions') !== paneBefore,
    })).toEqual({
      beforePoll: { ticked: [true, false], executeEnabled: true },
      afterPoll: { ticked: [true, false], executeEnabled: true },
      paneRebuilt: true,
    });
  });

  it('a report with no suggestions says so instead of showing an empty execute row', async () => {
    const h = harness(served(library));
    const container = await openReport(h, 1);
    const pane = container.querySelector('.ark-gardener-deletions') as HTMLElement;

    expect(saveResult('gardener-view-no-deletions', {
      text: pane.textContent,
      checkboxes: pane.querySelectorAll('input[type="checkbox"]').length,
      hasExecute: pane.querySelector('.ark-gardener-delete-run') !== null,
    })).toEqual({ text: '删除建议 · 0 条这次整理没有删除建议。', checkboxes: 0, hasExecute: false });
  });
});
