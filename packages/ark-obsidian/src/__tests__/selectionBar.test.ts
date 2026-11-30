import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_SETTINGS, type ArkSettings } from '../settings';
import {
  BAR_OFFSET_PX,
  SELECTION_ACTIONS,
  SELECTION_ACTION_LABELS,
  SelectionBar,
  type ResolvedSelection,
  type SelectionRect,
} from '../selectionBar';
import { anchorOf, selectionContextAt } from '../selection';
import type { ChatAttachment } from '../chatClient';
import { Notice } from './fixtures/obsidian';

/**
 * The selection bar, driven the way the host drives it: four buttons that appear, an action that
 * runs, and a popover that disappears.
 *
 * What this proves: which action produces which side effect (a chip / a `delete` remark / a tag
 * picker / the rewrite dialog), that dismissing creates nothing, that the bar never takes focus,
 * and that a stale selection is refused rather than acted on.
 *
 * What it cannot prove, because jsdom has no layout and no editor: that a real CodeMirror 6
 * selection survives a click (real focus retention), and that the bar lands over the real
 * selection (real `getBoundingClientRect`). Both need the browser pass DESIGN.md §6 requires.
 */

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;
vi.stubGlobal('document', doc);
vi.stubGlobal('window', dom.window);

const NOTE = ['# 标题', '', '这一段需要删减的句子。收尾。', '', '另一段。'].join('\n');

const SELECTION = selectionContextAt(NOTE, '需要删减的句子', '笔记/长文.md')!;

const RECT: SelectionRect = { left: 120, top: 240, bottom: 260, width: 90 };

interface Harness {
  bar: SelectionBar;
  attaches: ChatAttachment[];
  stored: string[];
  /** What `resolve()` answers; swap it to model a selection that went away. */
  current: ResolvedSelection | null;
  settings: ArkSettings;
}

function harness(overrides: Partial<ArkSettings> = {}): Harness {
  const state: Harness = {
    bar: null as unknown as SelectionBar,
    attaches: [],
    stored: [],
    current: { path: '笔记/长文.md', context: SELECTION, editor: asEditor(fakeEditor()) },
    settings: { ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok', ...overrides },
  };
  state.bar = new SelectionBar({
    resolve: async () => state.current,
    attach: (item) => state.attaches.push(item),
    stored: (path) => state.stored.push(path),
    activePath: () => state.current?.path ?? null,
    settings: () => state.settings,
  });
  return state;
}

/** A stand-in editor: `replaceRange` records what the rewrite callbacks would write. */
function fakeEditor() {
  return {
    listSelections: () => [
      { anchor: { line: 2, ch: 6 }, head: { line: 2, ch: 13 } },
    ],
    getValue: () => NOTE,
    written: [] as Array<{ text: string; from: unknown; to?: unknown }>,
    replaceRange(text: string, from: unknown, to?: unknown) {
      this.written.push({ text, from, to });
    },
  };
}

/** The stand-in only needs the two methods a capture reads plus `replaceRange`; the bar's
 * `ResolvedSelection.editor` is typed as Obsidian's full `Editor`, which jsdom cannot build. */
const asEditor = (editor: ReturnType<typeof fakeEditor>) => editor as never;

function barEl(): HTMLElement | null {
  return doc.querySelector('.ark-selection-bar');
}

function click(action: string): void {
  (barEl()!.querySelector(`[data-action="${action}"]`) as HTMLButtonElement).click();
}

/** Flush the microtask the bar's `await resolve()` sits on, plus the fetch it may start. */
const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

/** Click an action and wait for the resolved selection to reach the bar's handler. */
async function act(action: string): Promise<void> {
  click(action);
  await flush();
  await flush();
}

/**
 * The dialog's apply buttons stay disabled until a suggestion has arrived, so a test that wants
 * to press one has to wait for the request it fires on open to settle.
 */
async function enabled(selector: string): Promise<HTMLButtonElement> {
  let button: HTMLButtonElement | null = null;
  await vi.waitFor(() => {
    button = doc.querySelector(selector) as HTMLButtonElement | null;
    expect(button, `${selector} never rendered`).not.toBeNull();
    expect(button!.disabled, `${selector} stayed disabled`).toBe(false);
  });
  return button!;
}

/**
 * Press the dialog's 生成改写 button, the way a writer does.
 *
 * Opening the dialog no longer asks for anything, so every test that needs a suggestion must
 * start it explicitly — and that is the contract worth pinning, not an accident of mount order.
 */
async function askForRewrite(): Promise<void> {
  const generate = await enabled('.ark-inline-rewrite-generate');
  generate.click();
}

let posted: Array<Record<string, unknown>>;
let respond: (route: string) => { status: number; body: unknown };

beforeEach(() => {
  posted = [];
  respond = (route) =>
    route.includes('/v1/creation/inline')
      ? {
          status: 200,
          body: {
            rewritten: '改写后的文字',
            model: 'openai/fast',
            fallback_from: null,
            usage: { prompt: 10, completion: 8, total: 18 },
          },
        }
      : {
          status: 200,
          body: {
            id: 'a-1',
            note_path: '笔记/长文.md',
            scope: 'selection',
            tag: 'delete',
            status: 'open',
            anchor: null,
            comment: '',
            created_at: 'c',
            updated_at: 'u',
            line_range: [3, 3],
            drifted: false,
          },
        };
  globalThis.fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    posted.push(JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>);
    const { status, body } = respond(String(url));
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  }) as unknown as typeof fetch;
});

afterEach(() => {
  doc.body.replaceChildren();
  vi.restoreAllMocks();
});

describe('the bar’s four actions', () => {
  it('shows one row with the four actions in the documented order', () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');

    const labels = [...barEl()!.querySelectorAll('button')].map((b) => b.textContent);
    expect(labels).toEqual(SELECTION_ACTIONS.map((action) => SELECTION_ACTION_LABELS[action]));
    expect(labels).toEqual(['添加到对话', '快捷润色', '加批注', '删减']);
  });

  it('mounts on document.body, not inside whatever container happened to be current', () => {
    const h = harness();
    const host = doc.createElement('div');
    doc.body.appendChild(host);
    h.bar.show(RECT, '笔记/长文.md');

    // The blind spot: a fixed popover inside a transformed ancestor is hijacked and clipped.
    expect(barEl()!.parentElement).toBe(doc.body);
    expect(host.contains(barEl())).toBe(false);
  });

  it('positions itself above the selection from the rectangle it was given', () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');

    const el = barEl()!;
    expect(el.style.left).toBe('120px');
    // Above the selection by the pinned offset; the bar's height is unknown in jsdom, so the
    // top is the rectangle's top minus the offset minus the bar's own (fallback) height.
    expect(el.style.top).toBe(`${RECT.top - BAR_OFFSET_PX - 32}px`);
  });

  it('drops below the selection when there is no room above it', () => {
    const h = harness();
    h.bar.show({ left: 120, top: 4, bottom: 24, width: 90 }, '笔记/长文.md');

    expect(barEl()!.style.top).toBe(`${24 + BAR_OFFSET_PX}px`);
  });

  it('never takes focus: a mousedown on the bar is cancelled, so the editor keeps its selection', () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');

    const down = new dom.window.MouseEvent('mousedown', { bubbles: true, cancelable: true });
    // The listener calls preventDefault; a cancelled mousedown is what keeps the editor focused
    // (and therefore what keeps Ctrl/Cmd+C copying the original passage).
    (barEl()!.querySelector('button') as HTMLButtonElement).dispatchEvent(down);
    expect(down.defaultPrevented).toBe(true);
  });

  it('lets the comment box take focus while still cancelling it everywhere else', async () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    await act('annotate');
    (barEl()!.querySelector('[data-tag="rewrite"]') as HTMLButtonElement).click();

    const textarea = barEl()!.querySelector('textarea')!;
    const inBox = new dom.window.MouseEvent('mousedown', { bubbles: true, cancelable: true });
    textarea.dispatchEvent(inBox);
    expect(inBox.defaultPrevented).toBe(false);

    // ...and the tag buttons that led there were still focus-preserving.
    const again = harness();
    again.bar.show(RECT, '笔记/长文.md');
    const tag = new dom.window.MouseEvent('mousedown', { bubbles: true, cancelable: true });
    (barEl()!.querySelector('button') as HTMLButtonElement).dispatchEvent(tag);
    expect(tag.defaultPrevented).toBe(true);
  });

  it('添加到对话 turns the passage into a removable attachment chip and creates nothing else', async () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    await act('attach');
    await flush();

    expect(h.attaches).toEqual([
      {
        kind: 'selection',
        path: '笔记/长文.md',
        // The section the passage sits under names the chip.
        title: '标题',
        snippet: '需要删减的句子',
      },
    ]);
    // Burn-after-send is the composer's business; what this surface must not do is write.
    expect(posted).toHaveLength(0);
    expect(h.stored).toHaveLength(0);
    expect(barEl()).toBeNull();
  });

  it('删减 stores a delete remark with no comment, so one click is enough', async () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    await act('delete');
    await vi.waitFor(() => expect(posted).toHaveLength(1));

    expect(posted[0]).toMatchObject({ path: '笔记/长文.md', scope: 'selection', tag: 'delete' });
    // No comment: the server fills in its canonical instruction for `delete`.
    expect(posted[0].comment).toBeUndefined();
    // The anchor rides along, or the remark could never be relocated.
    expect(posted[0].anchor).toEqual(anchorOf(SELECTION));
    expect(h.stored).toEqual(['笔记/长文.md']);
    expect(barEl()).toBeNull();
  });

  it('加批注 picks a tag, then stores the typed comment against that tag', async () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    await act('annotate');

    const tags = [...barEl()!.querySelectorAll('[data-tag]')].map((b) => b.getAttribute('data-tag'));
    expect(tags).toEqual(['delete', 'rewrite', 'expand', 'verify', 'idea']);
    expect(barEl()!.querySelector('[data-tag="verify"]')!.textContent).toBe('查证');

    // The box is on screen with the tags now (one step, not two): it exists before any tag is
    // chosen, and choosing a tag only marks the choice.
    const input = barEl()!.querySelector('textarea') as HTMLTextAreaElement;
    expect(input).not.toBeNull();

    (barEl()!.querySelector('[data-tag="verify"]') as HTMLButtonElement).click();
    expect(barEl()!.querySelector('[data-tag="verify"]')!.getAttribute('aria-pressed')).toBe('true');
    input.value = '这个数据来源要核实。';
    input.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
    (barEl()!.querySelector('.ark-selection-save') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(posted).toHaveLength(1));
    await vi.waitFor(() => expect(h.stored).toEqual(['笔记/长文.md']));

    expect(posted[0]).toMatchObject({
      tag: 'verify',
      comment: '这个数据来源要核实。',
      scope: 'selection',
    });
  });

  it('changing the tag keeps what was already typed', async () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    await act('annotate');

    const input = barEl()!.querySelector('textarea') as HTMLTextAreaElement;
    input.value = '已经写了一半的意见';
    input.dispatchEvent(new dom.window.Event('input', { bubbles: true }));

    // Switching the intent must not throw away the sentence — that was the cost of the old
    // two-step flow, where the box was rebuilt from scratch on every tag click.
    (barEl()!.querySelector('[data-tag="expand"]') as HTMLButtonElement).click();
    const stillThere = barEl()!.querySelector('textarea') as HTMLTextAreaElement;
    expect(stillThere.value).toBe('已经写了一半的意见');
    expect(barEl()!.querySelector('[data-tag="expand"]')!.getAttribute('aria-pressed')).toBe('true');
    expect(barEl()!.querySelector('[data-tag="verify"]')!.getAttribute('aria-pressed')).toBe('false');
  });

  it('cancelling the picker stores nothing', async () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    await act('annotate');
    (barEl()!.querySelector('.ark-selection-cancel') as HTMLButtonElement).click();

    expect(barEl()).toBeNull();
    expect(posted).toHaveLength(0);
    expect(h.stored).toHaveLength(0);
  });

  it('快捷润色 opens the shared dialog pre-filled with the passage and its context', async () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    await act('rewrite');
    await flush();

    const dialog = doc.querySelector('.ark-selection-dialog')!;
    expect(dialog).not.toBeNull();
    // The dialog mounts on the body too, for the same clipping reason as the bar.
    expect(dialog.parentElement).toBe(doc.body);
    // It is the shared primitive, not a hand-built equivalent (DESIGN.md §5).
    expect(dialog.querySelector('.ark-inline-rewrite')).not.toBeNull();
    // The passage is under rewrite, and the bar is gone: two surfaces for one selection is one
    // too many.
    expect(barEl()).toBeNull();

    // Nothing is requested until the writer presses 生成改写: opening the dialog used to spend
    // a model call before the writer had said what they wanted.
    expect(postedFor('/v1/creation/inline')).toHaveLength(0);
    (dialog.querySelector('.ark-inline-rewrite-generate') as HTMLButtonElement).click();

    // The ask carries the passage and the surrounding prose.
    await vi.waitFor(() => expect(postedFor('/v1/creation/inline')).toHaveLength(1));
    expect(postedFor('/v1/creation/inline')[0]).toMatchObject({
      text: '需要删减的句子',
      action: 'polish',
      note_path: '笔记/长文.md',
    });
    expect(String(postedFor('/v1/creation/inline')[0].context_before)).toContain('这一段');
    expect(String(postedFor('/v1/creation/inline')[0].context_after)).toContain('收尾。');
  });

  it('替换原文 writes through the editor so the change joins Obsidian’s undo stack', async () => {
    const h = harness();
    const editor = h.current!.editor as unknown as ReturnType<typeof fakeEditor>;
    h.bar.show(RECT, '笔记/长文.md');
    await act('rewrite');
    await askForRewrite();

    const apply = await enabled('.ark-inline-rewrite-apply');
    apply.click();
    await flush();

    // One `replaceRange` over the captured range: no file write, no Git commit (ADR 0005).
    expect(editor.written).toEqual([
      { text: '改写后的文字', from: SELECTION.range.from, to: SELECTION.range.to },
    ]);
    expect(doc.querySelector('.ark-selection-dialog')).toBeNull();
  });

  it('在下方插入 keeps the passage and adds a paragraph below the selected paragraph', async () => {
    const h = harness();
    const editor = h.current!.editor as unknown as ReturnType<typeof fakeEditor>;
    h.bar.show(RECT, '笔记/长文.md');
    await act('rewrite');
    await askForRewrite();

    const insert = await enabled('.ark-inline-rewrite-insert');
    insert.click();
    await flush();

    expect(editor.written).toHaveLength(1);
    expect(editor.written[0].text).toBe('\n\n改写后的文字');
    // Inserted at the paragraph's end, with no `to`: nothing is replaced.
    expect(editor.written[0].from).toEqual(SELECTION.insertAt);
    expect(editor.written[0].to).toBeUndefined();
  });

  it('a failed store says so instead of closing as if it had saved', async () => {
    respond = () => ({ status: 422, body: { detail: 'anchor.exact must not be empty' } });
    Notice.shown.length = 0;
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    await act('delete');
    await vi.waitFor(() => expect(Notice.shown.join('\n')).toContain('保存批注失败'));

    // Nothing was recorded, so the next request must not report a remark that does not exist.
    expect(h.stored).toHaveLength(0);
  });
});

describe('dismissal creates nothing', () => {
  it('Esc closes the bar without a remark or a request', () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    doc.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

    // The surface owns the Esc listener; the bare bar exposes only hide(), so this asserts the
    // contract the surface relies on.
    h.bar.hide();
    expect(barEl()).toBeNull();
    expect(posted).toHaveLength(0);
    expect(h.stored).toHaveLength(0);
    expect(h.attaches).toHaveLength(0);
  });

  it('re-showing for another note replaces the bar instead of stacking a second one', () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    h.bar.show(RECT, '笔记/另一篇.md');

    expect(doc.querySelectorAll('.ark-selection-bar')).toHaveLength(1);
    expect(h.bar.isOpenFor('笔记/另一篇.md')).toBe(true);
    expect(h.bar.isOpenFor('笔记/长文.md')).toBe(false);
  });
});

describe('a selection that went away', () => {
  it('acts on nothing and closes when the selection is gone by the time the action runs', async () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    // The writer clicked in the editor and collapsed the selection.
    h.current = null;

    await act('delete');
    await flush();

    expect(posted).toHaveLength(0);
    expect(h.stored).toHaveLength(0);
    expect(barEl()).toBeNull();
  });

  it('refuses an action aimed at a note that is no longer the one in front', async () => {
    const h = harness();
    h.bar.show(RECT, '笔记/长文.md');
    h.current = { ...h.current!, path: '笔记/另一篇.md' };

    await act('attach');
    await flush();

    expect(h.attaches).toHaveLength(0);
    expect(barEl()).toBeNull();
  });
});

/** The bodies posted to one route, so the rewrite and annotation calls stay distinguishable. */
function postedFor(route: string): Array<Record<string, unknown>> {
  const calls = (globalThis.fetch as unknown as { mock: { calls: unknown[][] } }).mock.calls;
  const bodies: Array<Record<string, unknown>> = [];
  for (const call of calls) {
    if (String(call[0]).includes(route)) {
      bodies.push(JSON.parse(String((call[1] as RequestInit | undefined)?.body ?? '{}')));
    }
  }
  return bodies;
}
