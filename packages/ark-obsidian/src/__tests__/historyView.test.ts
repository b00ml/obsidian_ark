import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ArkMcpClient, ToolText } from '../mcpClient';
import { HistoryView } from '../historyView';
import { DEFAULT_SETTINGS } from '../settings';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;
vi.stubGlobal('document', doc);
vi.stubGlobal('window', dom.window);

/* The view drives Obsidian's DOM helpers; jsdom gets the same tiny polyfill the other shell
   tests use, plus `value`/`type` (the filter dropdown and the checkbox depend on them). */
type Options = { cls?: string | string[]; text?: string; attr?: Record<string, string>; value?: string; type?: string; placeholder?: string };
Object.assign(dom.window.Element.prototype, {
  empty(this: Element) { this.replaceChildren(); },
  addClass(this: Element, ...names: string[]) { this.classList.add(...names); },
  createEl(this: Element, tag: string, options: Options = {}) {
    const el = doc.createElement(tag);
    if (options.cls) el.className = [options.cls].flat().join(' ');
    if (options.text) el.textContent = options.text;
    if (options.type) (el as unknown as HTMLInputElement).type = options.type;
    if (options.value !== undefined) (el as unknown as HTMLInputElement).value = options.value;
    if (options.placeholder !== undefined) (el as unknown as HTMLInputElement).placeholder = options.placeholder;
    for (const [key, value] of Object.entries(options.attr ?? {})) el.setAttribute(key, value);
    this.append(el);
    return el;
  },
  createDiv(this: Element, options?: Options) { return this.createEl('div', options); },
  createSpan(this: Element, options?: Options) { return this.createEl('span', options); },
});

/** Deferred promise so tests decide the order in which client responses settle. */
function defer<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

// Row format of Core's `history` tool: SHA[:8]\tYYYY-MM-DD\tark(source): summary.
const ENTRY_A = 'abc12345\t2026-01-01\tark(obsidian): 第一轮修改';
const ENTRY_B = 'def67890\t2026-01-02\tark(ark-agent): 第二轮修改';
const LIST_A = [ENTRY_A, ENTRY_B].join('\n');
const LIST_B_ONLY = ENTRY_B;

const LIST_WITH_DIFF = [
  ENTRY_A,
  'diff --git a/笔记.md b/笔记.md',
  '--- a/笔记.md',
  '+++ b/笔记.md',
  '@@ -1,2 +1,2 @@',
  ' 标题',
  '-旧的一行',
  '+新的一行',
  ENTRY_B,
].join('\n');

const STALE_DIFF = [
  'diff --git a/陈旧.md b/陈旧.md',
  '--- a/陈旧.md',
  '+++ b/陈旧.md',
  '@@ -1 +1 @@',
  '-陈旧标记行',
  '+陈旧新行',
].join('\n');

let container: HTMLElement;
let client: ArkMcpClient;
let historyMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  container = doc.createElement('div');
  doc.body.appendChild(container);
  historyMock = vi.fn();
  client = { history: historyMock, undo: vi.fn() } as unknown as ArkMcpClient;
});

afterEach(() => {
  doc.body.replaceChildren();
  vi.restoreAllMocks();
});

function makeView(): HistoryView {
  // A token is set so connection problems surface the real network error, not the settings hint.
  const view = new HistoryView({ app: {} } as never, () => client, () => ({ ...DEFAULT_SETTINGS, token: 'test-token' }));
  view.host = container;
  return view;
}

describe('HistoryView diff rendering', () => {
  it('mounts SplitDiffView when a snapshot is expanded, and collapses on the second click', async () => {
    historyMock.mockResolvedValueOnce({ isError: false, text: LIST_A });
    const view = makeView();
    await view.onOpen();
    expect(container.querySelectorAll('.ark-history-entry')).toHaveLength(2);
    expect(container.querySelector('.ark-diff')).toBeNull();

    // Expanding shows the pending state first, then the mounted diff view.
    const pending = defer<ToolText>();
    historyMock.mockReturnValueOnce(pending.promise);
    (container.querySelector('.ark-history-head') as HTMLElement).click();
    expect(container.textContent).toContain('载入中');

    pending.resolve({ isError: false, text: LIST_WITH_DIFF });
    await flush();
    const diff = container.querySelector('.ark-diff');
    expect(diff).not.toBeNull();
    expect(container.querySelector('.ark-diff-file-path')?.textContent).toBe('笔记.md');
    // Word-level marks and text markers instead of a plain <pre> block.
    expect([...container.querySelectorAll('del')].map((e) => e.textContent)).toEqual(['旧']);
    expect([...container.querySelectorAll('ins')].map((e) => e.textContent)).toEqual(['新']);
    expect(container.querySelector('pre.ark-history-diff')).toBeNull();

    // Second click collapses; the mounted diff view goes away.
    (container.querySelector('.ark-history-head') as HTMLElement).click();
    await flush();
    expect(container.querySelector('.ark-diff')).toBeNull();
  });

  it('still shows a visible error state when the diff fetch fails', async () => {
    historyMock.mockResolvedValueOnce({ isError: false, text: LIST_A });
    const view = makeView();
    await view.onOpen();
    historyMock.mockRejectedValueOnce(new Error('断线了'));
    (container.querySelector('.ark-history-head') as HTMLElement).click();
    await flush();
    expect(container.querySelector('.ark-diff[role="alert"]')?.textContent).toContain('断线了');
  });
});

describe('HistoryView request generation guard', () => {
  it('discards a stale list response that resolves after a newer refresh', async () => {
    const slow = defer<ToolText>();
    const fast = defer<ToolText>();
    historyMock.mockReturnValueOnce(slow.promise).mockReturnValueOnce(fast.promise);
    const view = makeView();

    const first = view.refresh();
    const second = view.refresh();

    // The newer request resolves first and paints the view.
    fast.resolve({ isError: false, text: LIST_B_ONLY });
    await second;
    await flush();
    expect(container.textContent).toContain('第二轮修改');
    expect(container.querySelectorAll('.ark-history-entry')).toHaveLength(1);

    // The older response settles last — it must never repaint the newer list.
    slow.resolve({ isError: false, text: LIST_A });
    await first;
    await flush();
    expect(container.textContent).not.toContain('第一轮修改');
    expect(container.querySelectorAll('.ark-history-entry')).toHaveLength(1);
  });

  it('discards a stale diff fetch that resolves after a filter change', async () => {
    historyMock.mockResolvedValueOnce({ isError: false, text: LIST_A });
    const view = makeView();
    await view.onOpen();

    // Expand starts a slow diff fetch for the unfiltered view.
    const slowDiff = defer<ToolText>();
    historyMock.mockReturnValueOnce(slowDiff.promise);
    (container.querySelector('.ark-history-head') as HTMLElement).click();
    await flush();
    expect(container.textContent).toContain('载入中');

    // The user changes the source filter mid-flight; that refresh resolves quickly.
    const freshList = defer<ToolText>();
    historyMock.mockReturnValueOnce(freshList.promise);
    const select = container.querySelector('.ark-history-bar select') as HTMLSelectElement;
    select.value = 'obsidian';
    select.dispatchEvent(new dom.window.Event('change'));
    freshList.resolve({ isError: false, text: LIST_B_ONLY });
    await flush();
    // Call 1 was the initial refresh, call 2 the expand's diff fetch, call 3 this filtered refresh.
    expect(historyMock).toHaveBeenNthCalledWith(3, { source: 'obsidian' });
    expect(container.textContent).toContain('第二轮修改');

    // The stale diff response arrives last and must be dropped wholesale.
    slowDiff.resolve({ isError: false, text: STALE_DIFF });
    await flush();
    expect(container.textContent).not.toContain('陈旧标记行');
    expect(container.textContent).not.toContain('陈旧.md');
    expect(container.querySelectorAll('.ark-diff')).toHaveLength(0);
  });
});

describe('HistoryView preserved behaviours', () => {
  it('passes the chosen source and path to the history tool', async () => {
    historyMock.mockResolvedValue({ isError: false, text: LIST_A });
    const view = makeView();
    await view.onOpen();
    expect(historyMock).toHaveBeenNthCalledWith(1, {});

    const path = container.querySelector('.ark-history-bar input') as HTMLInputElement;
    path.value = '笔记.md';
    path.dispatchEvent(new dom.window.Event('change'));
    await flush();
    expect(historyMock).toHaveBeenLastCalledWith({ path: '笔记.md' });
  });

  it('keeps checkbox selection wired to the undo action', async () => {
    historyMock.mockResolvedValue({ isError: false, text: LIST_A });
    const view = makeView();
    await view.onOpen();
    const undoButton = () =>
      [...container.querySelectorAll('.ark-history-bar button')].find((b) =>
        b.textContent?.includes('撤销已选'),
      ) as HTMLButtonElement;
    expect(undoButton().disabled).toBe(true);

    (container.querySelector('.ark-history-check') as HTMLInputElement).click();
    await flush();
    expect(undoButton().disabled).toBe(false);
    expect(undoButton().textContent).toContain('(1)');
  });

  it('keeps the empty-state recovery path: clearing filters refreshes', async () => {
    historyMock.mockResolvedValueOnce({ isError: false, text: LIST_A });
    historyMock.mockResolvedValue({ isError: false, text: '' });
    const view = makeView();
    await view.onOpen();

    // With a filter set, the empty state offers "清除筛选" instead of a dead end.
    const select = container.querySelector('.ark-history-bar select') as HTMLSelectElement;
    select.value = 'obsidian';
    select.dispatchEvent(new dom.window.Event('change'));
    await flush();
    expect(container.textContent).toContain('没有匹配的 Ark 快照');

    (container.querySelector('.ark-empty-action') as HTMLButtonElement).click();
    await flush();
    expect(historyMock).toHaveBeenLastCalledWith({});
    expect(container.textContent).toContain('还没有快照');
  });
});
