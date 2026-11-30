import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AnnotationsView, type MarkdownEditorView } from '../annotationsView';
import { DEFAULT_SETTINGS } from '../settings';
import { Notice } from './fixtures/obsidian';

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
/** The `MarkdownView` the workspace reports as active; null = no editor open. */
let activeEditor: MarkdownEditorView | null;

function setEditor(view: MarkdownEditorView | null): void {
  activeEditor = view;
}

/** A recording stand-in for the editor surface `定位` touches. */
function fakeEditor(lines: string[] = []): {
  view: MarkdownEditorView;
  cursors: Array<{ line: number; ch: number }>;
  scrolls: Array<{ from: { line: number; ch: number }; to: { line: number; ch: number } }>;
} {
  const cursors: Array<{ line: number; ch: number }> = [];
  const scrolls: Array<{ from: { line: number; ch: number }; to: { line: number; ch: number } }> = [];
  const view: MarkdownEditorView = {
    file: { path: NOTE },
    editor: {
      setCursor(pos) { cursors.push(pos); },
      scrollIntoView(range) { scrolls.push(range); },
      getLine(line) { return lines[line] ?? '需要删减的句子。'; },
    },
  };
  return { view, cursors, scrolls };
}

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
    {
      workspace: {
        getActiveFile: () => getActiveFile(),
        getActiveViewOfType: () => activeEditor,
      },
    } as never,
    () => ({ ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok' }),
    (_initial, done) => done(promptAnswer),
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
  activeEditor = null;
  Notice.shown.length = 0;
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    if (init?.method === 'POST') {
      if (String(input).endsWith('/v1/annotations/migrate')) {
        return jsonResponse({ from_path: NOTE, to_path: '归档/长文.md', moved: 1 });
      }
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
  });

  it('locates a remark in the open editor, and refuses politely when the note is elsewhere', async () => {
    const view = makeView();
    await view.onOpen();
    const { view: editor, cursors, scrolls } = fakeEditor();
    setEditor(editor);

    view.locate({ ...OPEN_ANNOTATION });
    expect(cursors).toEqual([{ line: 6, ch: 0 }]);
    expect(scrolls).toHaveLength(1);

    // The editor shows another note: scrolling it would put the user in the wrong document.
    setEditor({ ...editor, file: { path: '笔记/另一篇.md' } });
    cursors.length = 0;
    scrolls.length = 0;
    view.locate({ ...OPEN_ANNOTATION });
    expect(cursors).toEqual([]);
    expect(scrolls).toEqual([]);
    expect(Notice.shown.join(' ')).toContain('请先在编辑器里打开这篇笔记。');
  });

  it('scrolls to the section of a drifted remark instead of selecting its lines', async () => {
    const view = makeView();
    await view.onOpen();
    const { view: editor, cursors, scrolls } = fakeEditor();
    setEditor(editor);

    view.locate({ ...OPEN_ANNOTATION, line_range: [5, 5], drifted: true });

    expect(cursors).toEqual([]);
    expect(scrolls).toHaveLength(1);
    expect(scrolls[0].from.line).toBe(4);
  });

  it('carries the annotations to the new path after a host rename, with no commit in the tab', async () => {
    const view = makeView();
    await view.onOpen();
    calls.length = 0;

    await view.migrate('笔记/长文.md', '归档/长文.md');

    const migrate = calls.find((call) => call.url.endsWith('/v1/annotations/migrate'));
    expect(migrate?.init?.method).toBe('POST');
    expect(JSON.parse(String(migrate?.init?.body))).toEqual({
      from_path: '笔记/长文.md',
      to_path: '归档/长文.md',
    });
    // The tab reloaded against the note the workspace now has in front, not the old path.
    expect(calls.some((call) => call.url.includes('/v1/annotations?'))).toBe(true);
  });

  it('reports a failed migration instead of leaving an orphan behind', async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init });
      if (init?.method === 'POST') return jsonResponse({ detail: 'annotations already exist' }, 409);
      return jsonResponse(LIST_BODY);
    }) as unknown as typeof fetch;
    const view = makeView();
    await view.onOpen();

    await view.migrate('笔记/长文.md', '归档/长文.md');

    expect(view.problem).toContain('409');
    expect(container.textContent).toContain('409');
  });
});
