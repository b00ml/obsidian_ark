import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ArkMainView } from '../mainView';
import { AnnotationEditorSync } from '../annotationEditorHost';
import { AnnotationsView } from '../annotationsView';
import { PluginViews } from '../pluginViews';
import { DEFAULT_SETTINGS } from '../settings';

/**
 * The two-way link between the editor and the `批注` tab, driven through the real `ArkMainView`.
 *
 * jsdom cannot render a decoration, so what is asserted here is the *handshake*: a click on an
 * underline reaches the view and lands on the tab with that card highlighted, and a card's `定位`
 * reaches the editor with the passage selected. Both directions are the parts Obsidian's own
 * runtime contributes nothing to — the DOM and the events are ours.
 */

const dom = new JSDOM('<!doctype html><html><body></body></html>', { pretendToBeVisual: true });
vi.stubGlobal('document', dom.window.document);
vi.stubGlobal('window', dom.window);
// jsdom has no layout engine: `scrollIntoView` is absent and `focus` throws on a detached node.
// Both are exactly the two calls the shell makes when it reveals a row.
const scrolled: string[] = [];
Object.assign(dom.window.Element.prototype, {
  scrollIntoView(this: Element) {
    scrolled.push((this as HTMLElement).dataset.annotationId ?? '');
  },
  empty(this: Element) { this.replaceChildren(); },
  addClass(this: Element, ...names: string[]) { this.classList.add(...names); },
  toggleClass(this: Element, name: string, enabled: boolean) { this.classList.toggle(name, enabled); },
  setText(this: Element, text: string) { this.textContent = text; },
  createEl(this: Element, tag: string, options: { cls?: string | string[]; text?: string; attr?: Record<string, string> } = {}) {
    const el = dom.window.document.createElement(tag);
    if (options.cls) el.className = [options.cls].flat().join(' ');
    if (options.text) el.textContent = options.text;
    for (const [key, value] of Object.entries(options.attr ?? {})) el.setAttribute(key, value);
    this.append(el);
    return el;
  },
  createDiv(this: Element, options?: { cls?: string | string[] }) { return (this as HTMLElement).createEl('div', options ?? {}); },
  createSpan(this: Element, options?: { cls?: string | string[]; text?: string }) { return (this as HTMLElement).createEl('span', options ?? {}); },
});

const NOTE = '笔记/长文.md';
const OTHER = '笔记/另一篇.md';

const SELECTION = {
  id: 'a-1',
  note_path: NOTE,
  scope: 'selection',
  tag: 'delete',
  status: 'open',
  anchor: { exact: '需要删减的句子。', prefix: '', suffix: '', heading: '小节', line_hint: [2, 2], base_hash: 'abc' },
  comment: '这句是废话，删掉。',
  created_at: '2026-11-30T10:00:00+08:00',
  updated_at: '2026-11-30T10:00:00+08:00',
  line_range: [2, 2],
  drifted: false,
};

const PAGE = {
  ...SELECTION,
  id: 'a-2',
  note_path: OTHER,
  scope: 'page',
  comment: '另一篇的整页想法。',
  anchor: null,
  line_range: null,
};

function listBody(path: string, annotations: unknown[]) {
  return new Response(
    JSON.stringify({
      note_path: path,
      content_hash: 'deadbeef',
      annotations,
      open_counts: annotations.length ? { [path]: annotations.length } : {},
    }),
    { status: 200, headers: { 'Content-Type': 'application/json' } },
  );
}

interface Fixture {
  view: ArkMainView;
  sync: AnnotationEditorSync;
  locate: ReturnType<typeof vi.fn>;
  setActiveFile: (path: string | null) => void;
}

let activePath: string | null;

/**
 * A main view with a real `AnnotationEditorSync` behind it.
 *
 * The plugin object is a plain double — everything the view touches is a setting, the plugin-views
 * catalogue, or the sync — while `app` is the thing the view reads for events and leaves. Only
 * `locate` is a spy: the jump itself is `annotationEditorHost.test.ts`'s subject.
 */
function makeView(options: { locate?: (annotation: unknown) => boolean } = {}): Fixture {
  const leaves: Array<{ view: unknown }> = [];
  const workspace = {
    on: vi.fn(() => ({})),
    offref: vi.fn(),
    getActiveFile: () => (activePath === null ? null : { path: activePath }),
    getActiveViewOfType: vi.fn(() => null),
    getLeavesOfType: () => leaves,
  };
  const app = { workspace, vault: { on: vi.fn(() => ({})), offref: vi.fn(), getName: () => 'test' } };
  const settings = { ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok' };
  const sync = new AnnotationEditorSync(
    { workspace: workspace as never, vault: app.vault as never },
    () => settings,
  );
  const locate = vi.fn(options.locate ?? (() => true));
  sync.locate = locate;
  const plugin = {
    settings,
    pluginViews: new PluginViews(() => settings, vi.fn(), async () => new Response('', { status: 503 })),
    mcp: vi.fn(),
    rememberSession: vi.fn(),
    annotations: sync,
  };
  const mainView = new ArkMainView({ app } as never, plugin as never);
  document.body.append(mainView.containerEl);
  return {
    view: mainView,
    sync,
    locate,
    setActiveFile: (path) => { activePath = path; },
  };
}

beforeEach(() => {
  activePath = NOTE;
  scrolled.length = 0;
  globalThis.fetch = vi.fn(async () => listBody(NOTE, [SELECTION])) as unknown as typeof fetch;
});

afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

describe('underline → 批注 tab', () => {
  it('switches to the tab and scrolls the matching card into view', async () => {
    const fixture = makeView();
    await fixture.view.onOpen();
    // The chat tab is current; the annotations tab has not been opened yet.
    expect(fixture.view.containerEl.querySelector('.ark-annotation-row')).toBeNull();

    await fixture.sync.select('a-1');

    await vi.waitFor(() => expect(fixture.view.containerEl.querySelector('.ark-annotation-row')).not.toBeNull());
    expect(fixture.view.containerEl.querySelector('.ark-annotation-comment')?.textContent).toBe('这句是废话，删掉。');
    // The row the editor sent us is the one scrolled to, and it wears the highlight class.
    expect(scrolled).toContain('a-1');
    expect(
      fixture.view.containerEl.querySelector('.ark-annotation-row[data-annotation-id="a-1"]')?.className,
    ).toContain('ark-annotation-row-active');
  });

  it('shows the tab even when the remark is no longer in the list', async () => {
    // The remark was resolved between the click and the load: the tab still opens (the user asked
    // for it), and no row is highlighted — the honest outcome, not an error.
    globalThis.fetch = vi.fn(async () => listBody(NOTE, [])) as unknown as typeof fetch;
    const fixture = makeView();
    await fixture.view.onOpen();

    await fixture.sync.select('a-gone');

    await vi.waitFor(() =>
      expect(fixture.view.containerEl.querySelector('.ark-annotations-view')).not.toBeNull(),
    );
    expect(fixture.view.containerEl.querySelector('.ark-annotation-row-active')).toBeNull();
  });

  it('follows a rename: the store is reloaded for the new path and the old lines are gone', async () => {
    const fixture = makeView();
    await fixture.view.onOpen();
    await fixture.sync.select('a-1');
    await vi.waitFor(() => expect(scrolled).toContain('a-1'));

    activePath = `${NOTE}-renamed.md`;
    globalThis.fetch = vi.fn(async () => listBody(activePath as string, [])) as unknown as typeof fetch;
    await fixture.sync.refresh();

    expect(fixture.sync.store.notePath).toBe(`${NOTE}-renamed.md`);
    expect(fixture.sync.store.candidates).toEqual([]);
  });

  it('stops routing to the tab once the view closes', async () => {
    const fixture = makeView();
    await fixture.view.onOpen();
    await fixture.view.onClose();

    await fixture.sync.select('a-1');

    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(fixture.view.containerEl.querySelector('.ark-annotation-row')).toBeNull();
  });
});

describe('card → editor', () => {
  it('runs 定位 through the editor layer from the card’s own button', async () => {
    const fixture = makeView();
    await fixture.view.onOpen();
    await fixture.sync.refresh();
    await fixture.sync.select('a-1');
    await vi.waitFor(() => expect(fixture.view.containerEl.querySelector('.ark-annotation-locate')).not.toBeNull());

    (fixture.view.containerEl.querySelector('.ark-annotation-locate') as HTMLButtonElement).click();

    expect(fixture.locate).toHaveBeenCalledTimes(1);
    expect(fixture.locate.mock.calls[0][0]).toMatchObject({ id: 'a-1', line_range: [2, 2] });
  });

  it('reports a miss instead of doing nothing when the editor cannot take the jump', async () => {
    // A `定位` button that silently does nothing is indistinguishable from a broken one.
    const fixture = makeView({ locate: () => false });
    await fixture.view.onOpen();
    await fixture.sync.select('a-1');    await vi.waitFor(() => expect(fixture.view.containerEl.querySelector('.ark-annotation-locate')).not.toBeNull());

    (fixture.view.containerEl.querySelector('.ark-annotation-locate') as HTMLButtonElement).click();

    const shown = (await import('../__tests__/fixtures/obsidian')).Notice.shown;
    expect(shown).toContain('在编辑器里找不到这段原文。');
  });
});

describe('AnnotationsView on its own', () => {
  it('exposes the loaded list so the editor layer can read it instead of re-requesting', async () => {
    const container = document.createElement('div');
    document.body.append(container);
    const loaded: Array<{ path: string | null; ids: string[] }> = [];
    const annotationsView = new AnnotationsView(
      { workspace: { getActiveFile: () => ({ path: NOTE }) } } as never,
      () => ({ ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok' }),
    );
    annotationsView.host = container;
    annotationsView.onLoaded = (path, list) => loaded.push({ path, ids: list.map((item) => item.id) });

    await annotationsView.onOpen();

    expect(loaded).toEqual([{ path: NOTE, ids: ['a-1'] }]);
    expect(annotationsView.items.map((item) => item.id)).toEqual(['a-1']);
    expect(annotationsView.loadedPath).toBe(NOTE);
  });

  it('highlights the requested row by id, not by position', async () => {
    const container = document.createElement('div');
    document.body.append(container);
    globalThis.fetch = vi.fn(async () =>
      listBody(NOTE, [SELECTION, { ...SELECTION, id: 'a-9', comment: '第二条。' }]),
    ) as unknown as typeof fetch;
    const annotationsView = new AnnotationsView(
      { workspace: { getActiveFile: () => ({ path: NOTE }) } } as never,
      () => ({ ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok' }),
    );
    annotationsView.host = container;

    await annotationsView.highlight('a-9');

    const row = annotationsView.rowFor('a-9');
    expect(row).not.toBeNull();
    expect(row?.className).toContain('ark-annotation-row-active');
    expect(annotationsView.rowFor('a-1')?.className).not.toContain('active');
  });

  it('drops the highlight when the note changes under it', async () => {
    const container = document.createElement('div');
    document.body.append(container);
    activePath = NOTE;
    const annotationsView = new AnnotationsView(
      { workspace: { getActiveFile: () => (activePath === null ? null : { path: activePath }) } } as never,
      () => ({ ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok' }),
    );
    annotationsView.host = container;
    await annotationsView.highlight('a-1');

    activePath = OTHER;
    globalThis.fetch = vi.fn(async () => listBody(OTHER, [PAGE])) as unknown as typeof fetch;
    await annotationsView.onActiveNoteChanged();

    // The id belonged to 笔记/长文.md; the new note has its own list and no row to highlight.
    expect(annotationsView.rowFor('a-1')).toBeNull();
    expect(annotationsView.has('a-1')).toBe(false);
  });
});

describe('AnnotationEditorSync fallbacks', () => {
  it('has a no-op select sink until a view wires one', () => {
    const sync = new AnnotationEditorSync(
      { workspace: {} as never, vault: {} as never },
      () => DEFAULT_SETTINGS,
    );

    expect(() => sync.select('a-1')).not.toThrow();
  });

  it('re-reads the list after an undo instead of trusting the ids it had cached', async () => {
    // Ticket 02's undo recreates a deleted remark under a *new* id, so the editor layer must never
    // diff against what it last saw — it takes whatever the reload produced, ids included.
    const fixture = makeView();
    await fixture.view.onOpen();
    await fixture.sync.refresh();
    const first = fixture.sync.store.candidates.map((item) => item.id);
    expect(first).toEqual(['a-1']);

    globalThis.fetch = vi.fn(async () =>
      listBody(NOTE, [{ ...SELECTION, id: 'a-fresh-id-after-undo' }]),
    ) as unknown as typeof fetch;
    await fixture.sync.refresh();

    expect(fixture.sync.store.candidates.map((item) => item.id)).toEqual(['a-fresh-id-after-undo']);
  });
});
