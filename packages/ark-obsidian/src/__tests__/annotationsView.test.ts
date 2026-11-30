import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AnnotationsView } from '../annotationsView';
import { AnnotationOpenCounts } from '../annotationsCache';
import { DEFAULT_SETTINGS } from '../settings';

/**
 * The `批注` tab as the shell runs it: it reads the active note from the workspace, asks
 * `/v1/annotations` for that note's remarks, and mounts the shared panel. Everything observed
 * here is public — the DOM the tab draws and the HTTP requests it makes.
 */

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;
vi.stubGlobal('document', doc);
vi.stubGlobal('window', dom.window);

type Options = { cls?: string | string[]; text?: string; attr?: Record<string, string> };
Object.assign(dom.window.Element.prototype, {
  empty(this: Element) { this.replaceChildren(); },
  addClass(this: Element, ...names: string[]) { this.classList.add(...names); },
  toggleClass(this: Element, name: string, enabled: boolean) { this.classList.toggle(name, enabled); },
  createEl(this: Element, tag: string, options: Options = {}) {
    const el = doc.createElement(tag);
    if (options.cls) el.className = [options.cls].flat().join(' ');
    if (options.text) el.textContent = options.text;
    for (const [key, value] of Object.entries(options.attr ?? {})) el.setAttribute(key, value);
    this.append(el);
    return el;
  },
  createDiv(this: Element, options?: Options) { return this.createEl('div', options); },
  createSpan(this: Element, options?: Options) { return this.createEl('span', options); },
});

const NOTE = '笔记/长文.md';

const OPEN_ANNOTATION = {
  id: 'a-20261130-aaa111',
  note_path: NOTE,
  scope: 'selection' as const,
  tag: 'delete' as const,
  status: 'open' as const,
  anchor: { exact: '需要删减的句子。', prefix: '', suffix: '', heading: '小节', line_hint: [7, 7] as [number, number], base_hash: 'abc' },
  comment: '这句是废话，删掉。',
  created_at: '2026-11-30T10:00:00+08:00',
  updated_at: '2026-11-30T10:00:00+08:00',
  line_range: [7, 7],
  drifted: false,
};

const LIST_BODY = {
  note_path: NOTE,
  content_hash: 'deadbeef',
  annotations: [OPEN_ANNOTATION],
  open_counts: { [NOTE]: 1 },
};

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

interface FetchCall {
  url: string;
  init: RequestInit | undefined;
}

let calls: FetchCall[];
let container: HTMLElement;
let getActiveFile: () => { path: string } | null;
let promptAnswer: string | null;
/** The plugin's live tally cache: the badge and the chat request both read this one object. */
let counts: AnnotationOpenCounts;

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

/** The view takes its prompt as a parameter, so the whole `+ 整页` flow runs without Obsidian. */
function makeView(): AnnotationsView {
  const view = new AnnotationsView(
    // The workspace is re-read on every refresh, exactly as Obsidian's is: switching notes
    // between two calls must be visible, so the file is looked up through the variable.
    { workspace: { getActiveFile: () => getActiveFile() } } as never,
    () => ({ ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok' }),
    (_initial, done) => done(promptAnswer),
    counts,
  );
  view.host = container;
  return view;
}

beforeEach(() => {
  container = doc.createElement('div');
  doc.body.appendChild(container);
  calls = [];
  promptAnswer = '整页想法。';
  getActiveFile = () => ({ path: NOTE });
  counts = new AnnotationOpenCounts();
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    if (init?.method === 'POST') {
      return jsonResponse({ ...OPEN_ANNOTATION, id: 'a-20261130-new999', scope: 'page', tag: 'idea', anchor: null, comment: '整页想法。', line_range: null });
    }
    return jsonResponse(LIST_BODY);
  }) as unknown as typeof fetch;
});

afterEach(() => {
  doc.body.replaceChildren();
  vi.restoreAllMocks();
});

describe('AnnotationsView', () => {
  it('loads the active note’s annotations and renders them through the shared panel', async () => {
    const view = makeView();
    await view.onOpen();

    expect(calls[0].url).toContain('/v1/annotations');
    expect(calls[0].url).toContain('status=open');
    expect(decodeURIComponent(calls[0].url)).toContain(`path=${NOTE}`);
    expect(container.querySelector('.ark-annotation-row')).not.toBeNull();
    expect(container.querySelector('.ark-annotation-comment')?.textContent).toBe('这句是废话，删掉。');
    expect(container.querySelector('.ark-annotation-add')?.textContent).toBe('+ 整页');
  });

  it('says so instead of listing nothing when no note is open', async () => {
    getActiveFile = () => null;
    const view = makeView();
    await view.onOpen();

    expect(container.textContent).toContain('还没有打开的笔记');
    expect(calls).toHaveLength(0);
  });

  it('stores a `+ 整页` annotation and shows the list with the new item', async () => {
    const view = makeView();
    await view.onOpen();

    view.addPageAnnotation();
    await vi.waitFor(() => expect(calls.some((call) => call.init?.method === 'POST')).toBe(true));
    await flush();

    const posted = calls.find((call) => call.init?.method === 'POST');
    const body = JSON.parse(String(posted?.init?.body));
    expect(body).toMatchObject({ path: NOTE, scope: 'page', tag: 'idea', comment: '整页想法。' });
    expect(body.anchor).toBeUndefined();
    // The list reloaded after the write rather than trusting the local copy.
    expect(calls.filter((call) => call.init?.method !== 'POST').length).toBeGreaterThan(1);
  });

  it('stores nothing when the whole-page prompt is cancelled', async () => {
    promptAnswer = null;
    const view = makeView();
    await view.onOpen();

    view.addPageAnnotation();
    await flush();

    expect(calls.filter((call) => call.init?.method === 'POST')).toHaveLength(0);
  });

  it('reports a rejected write instead of silently doing nothing', async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init });
      if (init?.method === 'POST') return jsonResponse({ detail: 'note not found' }, 404);
      return jsonResponse(LIST_BODY);
    }) as unknown as typeof fetch;
    const view = makeView();
    await view.onOpen();

    view.addPageAnnotation();
    await vi.waitFor(() => expect(view.problem).toContain('404'));
  });

  it('shows the server’s message when the list itself fails', async () => {
    globalThis.fetch = vi.fn(async () => jsonResponse({ detail: 'boom' }, 500)) as unknown as typeof fetch;
    const view = makeView();
    await view.onOpen();

    expect(view.problem).toContain('500');
    expect(container.textContent).toContain('500');
  });

  it('follows the workspace: switching notes reloads that note’s annotations', async () => {
    const view = makeView();
    await view.onOpen();
    expect(calls).toHaveLength(1);

    getActiveFile = () => ({ path: '笔记/另一篇.md' });
    await view.onActiveNoteChanged();

    expect(calls).toHaveLength(2);
    expect(decodeURIComponent(calls[1].url)).toContain('path=笔记/另一篇.md');
  });

  it('asks the server for the open count so the tab badge can show it', async () => {
    const view = makeView();
    await view.onOpen();

    expect(view.openCount()).toBe(1);
    // The same answer feeds the plugin-wide cache, which is what the next chat request reads:
    // one number, two surfaces, no way for them to disagree.
    expect(counts.countFor(NOTE)).toBe(1);
  });

  it('counts a remark stored from the selection bar before the list has reloaded', async () => {
    const view = makeView();
    await view.onOpen();
    expect(view.openCount()).toBe(1);

    // The selection bar stores its remark through the same cache and then asks for the reload.
    counts.increment(NOTE);
    expect(view.openCount()).toBe(2);
  });

  it('drops the tally when no note is open, so switching notes leaves no stale count', async () => {
    const view = makeView();
    await view.onOpen();
    expect(counts.countFor(NOTE)).toBe(1);

    getActiveFile = () => null;
    await view.onActiveNoteChanged();

    expect(view.openCount()).toBe(0);
    expect(counts.countFor(NOTE)).toBe(0);
  });
});
