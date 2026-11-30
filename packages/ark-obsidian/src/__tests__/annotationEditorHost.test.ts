import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AnnotationEditorSync, editorPort } from '../annotationEditorHost';
import { DEFAULT_SETTINGS } from '../settings';

/**
 * The Obsidian-side half: which note is loaded, which editor `定位` jumps in, and what stops
 * listening when. The workspace and editor are plain objects here — every rule under test is a
 * decision over them, and jsdom cannot run Obsidian's own `Editor`.
 */

const dom = new JSDOM('<!doctype html><html><body></body></html>');
vi.stubGlobal('document', dom.window.document);
vi.stubGlobal('window', dom.window);

const NOTE = '笔记/长文.md';
const OTHER = '笔记/另一篇.md';
const LINES = ['# 标题', '第一段需要删减的句子。', '', '第三段。'];

const OPEN_DELETE = {
  id: 'a-1',
  tag: 'delete',
  status: 'open',
  line_range: [2, 2],
  drifted: false,
};

/** A stand-in for Obsidian's editor: records what `定位` asked it to do. */
function fakeEditor(lines: string[] = LINES) {
  const calls: string[] = [];
  const editor = {
    lineCount: () => lines.length,
    getLine: (line: number) => lines[line] ?? '',
    scrollIntoView: (range: { from: { line: number } }, center?: boolean) => {
      calls.push(`scroll:${range.from.line}:${center === true ? 'center' : 'plain'}`);
    },
    setSelection: (from: { line: number; ch: number }, to?: { line: number; ch: number }) => {
      calls.push(`select:${from.line}:${from.ch}-${to?.line}:${to?.ch}`);
    },
    focus: () => calls.push('focus'),
  };
  return { editor, calls };
}

/** A leaf showing one note, as `getLeavesOfType('markdown')` returns them. */
function leaf(path: string, editor: ReturnType<typeof fakeEditor>['editor']) {
  return { view: { file: { path }, editor } };
}

interface WorkspaceDouble {
  activeFile: { path: string } | null;
  activeView: unknown;
  leaves: Array<{ view?: unknown }>;
  handlers: Map<string, Array<() => unknown>>;
  offrefs: unknown[];
  workspace: {
    getActiveFile: () => { path: string } | null;
    getActiveViewOfType: (type: unknown) => unknown;
    getLeavesOfType: (viewType: string) => Array<{ view?: unknown }>;
    on: (name: string, callback: () => unknown) => unknown;
    offref: (ref: unknown) => void;
  };
}

function workspaceDouble(): WorkspaceDouble {
  const double: WorkspaceDouble = {
    activeFile: { path: NOTE },
    activeView: null,
    leaves: [],
    handlers: new Map(),
    offrefs: [],
    workspace: {
      getActiveFile: () => double.activeFile,
      getActiveViewOfType: () => double.activeView,
      getLeavesOfType: () => double.leaves,
      on: (name, callback) => {
        const list = double.handlers.get(name) ?? [];
        list.push(callback);
        double.handlers.set(name, list);
        return { name, callback };
      },
      offref: (ref) => double.offrefs.push(ref),
    },
  };
  return double;
}

interface VaultDouble {
  handlers: Map<string, Array<() => unknown>>;
  offrefs: unknown[];
  vault: { on: (name: string, callback: () => unknown) => unknown; offref: (ref: unknown) => void };
}

function vaultDouble(): VaultDouble {
  const double: VaultDouble = {
    handlers: new Map(),
    offrefs: [],
    vault: {
      on: (name, callback) => {
        const list = double.handlers.get(name) ?? [];
        list.push(callback);
        double.handlers.set(name, list);
        return { name, callback };
      },
      offref: (ref) => double.offrefs.push(ref),
    },
  };
  return double;
}

let sync: AnnotationEditorSync;
let workspace: WorkspaceDouble;
let vault: VaultDouble;

function makeSync(): AnnotationEditorSync {
  return new AnnotationEditorSync(
    { workspace: workspace.workspace as never, vault: vault.vault as never },
    () => ({ ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok' }),
  );
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

/** A promise whose resolution the test controls — the shape `Promise.withResolvers` gives. */
function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

/** One note's annotation list as `/v1/annotations` answers it. */
function listBody(path: string, annotations: unknown[] = [OPEN_DELETE]) {
  return jsonResponse({
    note_path: path,
    content_hash: 'deadbeef',
    annotations,
    open_counts: annotations.length ? { [path]: annotations.length } : {},
  });
}

beforeEach(() => {
  workspace = workspaceDouble();
  vault = vaultDouble();
  sync = makeSync();
  globalThis.fetch = vi.fn(async () => listBody(NOTE)) as unknown as typeof fetch;
});

afterEach(() => {
  sync.stop();
  vi.restoreAllMocks();
});

describe('AnnotationEditorSync.loading', () => {
  it('loads the active note’s open annotations into the store', async () => {
    await sync.refresh();

    const asked = String((globalThis.fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0][0]);
    expect(asked).toContain('/v1/annotations');
    expect(asked).toContain('status=open');
    expect(decodeURIComponent(asked)).toContain(`path=${NOTE}`);
    expect(sync.store.notePath).toBe(NOTE);
    expect(sync.store.candidates.map((item) => item.id)).toEqual(['a-1']);
  });

  it('clears the store when no note is open, so neither note gets last note’s lines', async () => {
    sync.store.set(OTHER, [OPEN_DELETE]);

    workspace.activeFile = null;
    await sync.refresh();

    expect(sync.store.notePath).toBeNull();
    expect(sync.store.candidates).toEqual([]);
  });

  it('empties this note’s lines when the request fails instead of keeping the last answer', async () => {
    sync.store.set(NOTE, [OPEN_DELETE]);
    globalThis.fetch = vi.fn(async () => jsonResponse({ detail: 'boom' }, 500)) as unknown as typeof fetch;

    await sync.refresh();

    // The note is still named (so the editor knows what it is looking at) but holds no remarks:
    // a stale underline would point at text the server no longer vouches for.
    expect(sync.store.notePath).toBe(NOTE);
    expect(sync.store.candidates).toEqual([]);
  });

  it('lets only the newest load write, so a slow response cannot resurrect an old note', async () => {
    const slow = deferred<Response>();
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(() => slow.promise) // for 笔记/长文.md, resolved late
      .mockImplementationOnce(async () => listBody(OTHER, [{ ...OPEN_DELETE, id: 'b-1' }]));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const stale = sync.refresh(); // note A in flight
    workspace.activeFile = { path: OTHER };
    const fresh = sync.refresh(); // note B answers first
    await fresh;

    slow.resolve(listBody(NOTE));
    await stale;

    expect(sync.store.notePath).toBe(OTHER);
    expect(sync.store.candidates.map((item) => item.id)).toEqual(['b-1']);
  });

  it('adopts the tab’s list instead of asking the server a second time', async () => {
    const fetchMock = vi.fn();
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    sync.adopt(NOTE, [OPEN_DELETE]);

    expect(fetchMock).not.toHaveBeenCalled();
    expect(sync.store.notePath).toBe(NOTE);
    expect(sync.store.candidates).toHaveLength(1);
  });
});

describe('AnnotationEditorSync.following', () => {
  it('registers one listener per event and reports how many are live', () => {
    sync.start();

    expect(sync.listenerCount).toBe(3);
    expect([...workspace.handlers.keys()].sort()).toEqual(['active-leaf-change', 'file-open']);
    expect([...vault.handlers.keys()]).toEqual(['rename']);
  });

  it('ignores a second start, so a reload cannot double the listeners', () => {
    sync.start();
    sync.start();
    sync.start();

    expect(sync.listenerCount).toBe(3);
    expect(workspace.handlers.get('file-open')).toHaveLength(1);
    expect(vault.handlers.get('rename')).toHaveLength(1);
  });

  it('releases every listener and clears the store on stop', () => {
    sync.start();
    sync.store.set(NOTE, [OPEN_DELETE]);

    sync.stop();

    expect(sync.listenerCount).toBe(0);
    expect(workspace.offrefs).toHaveLength(3);
    expect(sync.store.notePath).toBeNull();
    expect(sync.store.candidates).toEqual([]);
  });

  it('tolerates stop without start, and stop twice', () => {
    expect(() => sync.stop()).not.toThrow();
    sync.start();
    sync.stop();
    expect(() => sync.stop()).not.toThrow();
    expect(sync.listenerCount).toBe(0);
  });

  it('reloads when the workspace opens a note, changes leaf, or renames', async () => {
    sync.start();
    const fire = (name: string) => {
      for (const handler of workspace.handlers.get(name) ?? []) void handler();
      for (const handler of vault.handlers.get(name) ?? []) void handler();
    };

    workspace.activeFile = { path: OTHER };
    fire('file-open');
    await vi.waitFor(() => expect(sync.store.notePath).toBe(OTHER));

    fire('active-leaf-change');
    fire('rename');
    await vi.waitFor(() =>
      expect((globalThis.fetch as unknown as ReturnType<typeof vi.fn>).mock.calls.length).toBe(3),
    );
  });

  it('stops writing after stop, even with a load still in flight', async () => {
    const slow = deferred<Response>();
    globalThis.fetch = vi.fn(() => slow.promise) as unknown as typeof fetch;

    const pending = sync.refresh();
    sync.stop();
    slow.resolve(listBody(NOTE));
    await pending;

    expect(sync.store.notePath).toBeNull();
    expect(sync.store.candidates).toEqual([]);
  });
});

describe('AnnotationEditorSync.locate', () => {
  it('scrolls an open editor to the range and selects the anchored phrase', () => {
    const { editor, calls: editorCalls } = fakeEditor();
    workspace.leaves = [leaf(NOTE, editor)];

    const located = sync.locate({ note_path: NOTE, line_range: [2, 2], anchor: { exact: '需要删减的句子' } });

    expect(located).toBe(true);
    // Scroll, then select, then focus — in that order, so the user sees where the cursor landed.
    expect(editorCalls).toEqual(['scroll:1:center', 'select:1:3-1:10', 'focus']);
  });

  it('jumps in the active editor when it already shows the note', () => {
    const { editor, calls: editorCalls } = fakeEditor();
    workspace.activeView = { file: { path: NOTE }, editor };

    expect(sync.locate({ note_path: NOTE, line_range: [4, 4], anchor: { exact: '第三段' } })).toBe(true);
    expect(editorCalls[0]).toBe('scroll:3:center');
  });

  it('uses the note’s own leaf when the active view is the panel, not the editor', () => {
    // This is the real case: clicking 定位 focuses the 批注 tab, so the active view is not markdown.
    const { editor, calls: editorCalls } = fakeEditor();
    const panel = { file: { path: NOTE }, editor: undefined };
    workspace.activeView = panel;
    workspace.leaves = [leaf(OTHER, fakeEditor().editor), leaf(NOTE, editor)];

    expect(sync.locate({ note_path: NOTE, line_range: [4, 4], anchor: { exact: '第三段' } })).toBe(true);
    expect(editorCalls[0]).toBe('scroll:3:center');
  });

  it('reports a miss when no editor shows that note', () => {
    workspace.leaves = [leaf(OTHER, fakeEditor().editor)];

    expect(sync.locate({ note_path: NOTE, line_range: [2, 2], anchor: { exact: 'x' } })).toBe(false);
  });

  it('reports a miss instead of clamping a range the document cannot hold', () => {
    const { editor, calls: editorCalls } = fakeEditor();
    workspace.leaves = [leaf(NOTE, editor)];

    expect(sync.locate({ note_path: NOTE, line_range: [40, 41], anchor: { exact: 'x' } })).toBe(false);
    expect(editorCalls).toEqual([]);
  });

  it('still lands on the right lines for a drifted remark, when the server gave a fallback range', () => {
    // Ticket 03 hands a drifted remark its section heading's line. That is a real place to look,
    // and `定位` promises to take the reader there — the passage itself is what is unknown.
    const { editor, calls: editorCalls } = fakeEditor();
    workspace.leaves = [leaf(NOTE, editor)];

    const located = sync.locate({ note_path: NOTE, line_range: [1, 1], anchor: { exact: 'gone' } });

    expect(located).toBe(true);
    expect(editorCalls).toEqual(['scroll:0:center', 'select:0:0-0:4', 'focus']);
  });
});

describe('editorPort', () => {
  it('reads the live buffer line by line, so a trailing newline adds no phantom line', () => {
    const lines = ['# 标题', '第一段。', ''];
    const { editor } = fakeEditor(lines);

    expect(editorPort(editor).lines()).toEqual(lines);
  });
});
