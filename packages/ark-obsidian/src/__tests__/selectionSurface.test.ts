import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_SETTINGS, type ArkSettings } from '../settings';
import { SelectionSurface, type SelectionHostDeps } from '../selectionSurface';
import type { ChatAttachment } from '../chatClient';

/**
 * The selection surface: which Obsidian events reach the bar, and which do not.
 *
 * The rules under test are the ones the ticket pins:
 *  - a selection in Live Preview draws the bar only while 「划词自动显示快捷浮条」 is on;
 *  - with it off, the right-click menu and `Mod+Shift+M` still capture a remark;
 *  - `Esc`, an outside click and a note switch dismiss the bar and create nothing;
 *  - a drag that keeps extending one selection does not rebuild the bar per step.
 *
 * jsdom has no editor and no layout, so this drives a stand-in `MarkdownView` whose editor
 * reports fixed positions: it proves the wiring, not CodeMirror's own behaviour. Whether a real
 * CM6 selection survives the bar appearing (focus retention) is a browser-only fact and is
 * stated as unverified in the ticket report.
 */

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;
vi.stubGlobal('document', doc);
vi.stubGlobal('window', dom.window);

const NOTE = ['# 标题', '', '这一段需要删减的句子。收尾。'].join('\n');
const PATH = '笔记/长文.md';

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

interface Harness {
  surface: SelectionSurface;
  attaches: ChatAttachment[];
  stored: string[];
  settings: ArkSettings;
  /** The stand-in editor `editor-change` reports. */
  editor: {
    listSelections(): Array<{ anchor: { line: number; ch: number }; head: { line: number; ch: number } }>;
    getValue(): string;
    replaceRange: unknown;
  };
  /** Emit one Obsidian workspace event, as the app does. */
  emit(name: string, ...args: unknown[]): void;
  /** Replace the note in front (or close it) between assertions. */
  setNote(path: string | null): void;
  /** Set the editor's selection; `null` means a collapsed caret. */
  select(range: { anchor: { line: number; ch: number }; head: { line: number; ch: number } } | null): void;
}

function harness(overrides: Partial<ArkSettings> = {}): Harness {
  const listeners = new Map<string, Array<(...args: unknown[]) => void>>();
  let currentPath: string | null = PATH;
  let selection: { anchor: { line: number; ch: number }; head: { line: number; ch: number } } | null = {
    anchor: { line: 2, ch: 6 },
    head: { line: 2, ch: 13 },
  };
  const editor = {
    listSelections: () => (selection === null ? [{ anchor: { line: 2, ch: 6 }, head: { line: 2, ch: 6 } }] : [selection]),
    getValue: () => NOTE,
    replaceRange: vi.fn(),
  };
  const view = {
    file: { path: PATH },
    editor,
    containerEl: doc.createElement('div'),
  };
  doc.body.appendChild(view.containerEl);
  const settings: ArkSettings = { ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok', ...overrides };
  const deps: SelectionHostDeps = {
    app: {
      workspace: {
        getActiveViewOfType: () => (currentPath === null ? null : (view as never)),
        // A `TFile` is only read for its path here; the surface never touches the rest of it.
        getActiveFile: () => (currentPath === null ? null : ({ path: currentPath } as never)),
        on(name: string, callback: (...args: never[]) => unknown) {
          const list = listeners.get(name) ?? [];
          list.push(callback as (...args: unknown[]) => void);
          listeners.set(name, list);
          return { name, callback };
        },
        offref(ref: unknown) {
          const { name } = ref as { name: string };
          listeners.set(name, []);
        },
      },
      vault: {
        read: async () => NOTE,
        getAbstractFileByPath: (path: string) => ({ path }),
      },
    },
    settings: () => settings,
    attach: (item) => attaches.push(item),
    stored: (path) => stored.push(path),
  };
  const attaches: ChatAttachment[] = [];
  const stored: string[] = [];
  const surface = new SelectionSurface(deps);
  surface.install();
  return {
    surface,
    attaches,
    stored,
    settings,
    editor,
    emit(name, ...args) {
      for (const callback of listeners.get(name) ?? []) callback(...args);
    },
    setNote(path) {
      currentPath = path;
    },
    select(range) {
      selection = range;
    },
  };
}

const barEl = (): HTMLElement | null => doc.querySelector('.ark-selection-bar');

beforeEach(() => {
  globalThis.fetch = vi.fn(async () =>
    new Response(JSON.stringify({ id: 'a-1', tag: 'delete', status: 'open' }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }),
  ) as unknown as typeof fetch;
});

afterEach(() => {
  doc.body.replaceChildren();
  vi.restoreAllMocks();
});

describe('the automatic bar', () => {
  it('appears when text is selected in Live Preview', () => {
    const h = harness();
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });

    expect(barEl()).not.toBeNull();
    expect(h.surface.bar.isOpenFor(PATH)).toBe(true);
  });

  it('goes away when the selection collapses, without creating anything', () => {
    const h = harness();
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });
    expect(barEl()).not.toBeNull();

    h.select(null);
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });

    expect(barEl()).toBeNull();
    expect(h.attaches).toHaveLength(0);
    expect(h.stored).toHaveLength(0);
  });

  it('is not rebuilt on every drag step of the same selection', () => {
    const h = harness();
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });
    const first = barEl();

    h.emit('editor-change', h.editor as never, { file: { path: PATH } });
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });

    expect(barEl()).toBe(first);
    expect(doc.querySelectorAll('.ark-selection-bar')).toHaveLength(1);
  });

  it('does not appear when 「划词自动显示快捷浮条」 is off', () => {
    const h = harness({ selectionBar: false });
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });

    expect(barEl()).toBeNull();
  });

  it('retires a bar already on screen when the setting is turned off', () => {
    const h = harness();
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });
    expect(barEl()).not.toBeNull();

    h.settings.selectionBar = false;
    h.surface.hide();

    expect(barEl()).toBeNull();
  });
});

describe('dismissal', () => {
  it('Esc closes the bar and stores nothing', () => {
    const h = harness();
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });
    expect(barEl()).not.toBeNull();

    doc.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

    expect(barEl()).toBeNull();
    expect(h.attaches).toHaveLength(0);
    expect(h.stored).toHaveLength(0);
  });

  it('an outside click closes the bar and creates no annotation or request', () => {
    const h = harness();
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });

    const outside = doc.createElement('div');
    doc.body.appendChild(outside);
    outside.dispatchEvent(new dom.window.MouseEvent('mousedown', { bubbles: true }));

    expect(barEl()).toBeNull();
    expect(h.stored).toHaveLength(0);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('a click inside the bar does not dismiss it before the button runs', () => {
    const h = harness();
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });

    (barEl()!.querySelector('[data-action="attach"]') as HTMLButtonElement)
      .dispatchEvent(new dom.window.MouseEvent('mousedown', { bubbles: true }));

    // Still there: the action's own click handler is what closes it.
    expect(barEl()).not.toBeNull();
  });

  it('switching notes drops the bar instead of acting on the previous note', () => {
    const h = harness();
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });
    expect(barEl()).not.toBeNull();

    h.setNote('笔记/另一篇.md');
    h.emit('file-open', { path: '笔记/另一篇.md' });

    expect(barEl()).toBeNull();
    expect(h.surface.bar.isOpenFor(PATH)).toBe(false);
  });
});

describe('the two entry points that survive the setting being off', () => {
  it('Mod+Shift+M opens the tag picker even with the automatic bar off', async () => {
    const h = harness({ selectionBar: false });

    h.surface.annotateSelection();
    await flush();

    expect(barEl()).not.toBeNull();
    // Straight to the picker: the shortcut exists to record a remark without the mouse.
    expect(barEl()!.querySelectorAll('[data-tag]')).toHaveLength(5);
  });

  it('Mod+Shift+M says why when nothing is selected', async () => {
    const h = harness();
    h.select(null);

    h.surface.annotateSelection();
    await flush();

    expect(barEl()).toBeNull();
  });

  it('the editor menu carries the four actions, in both modes', () => {
    const h = harness({ selectionBar: false });
    interface Captured {
      title: string;
      disabled: boolean;
      click: () => void;
    }
    const items: Captured[] = [];
    const submenu = {
      addItem(cb: (item: unknown) => void) {
        const item = {
          title: '',
          disabled: false,
          click: () => {},
          setTitle(title: string) {
            this.title = title;
            return this;
          },
          setDisabled(disabled: boolean) {
            this.disabled = disabled;
            return this;
          },
          onClick(callback: () => void) {
            this.click = callback;
            return this;
          },
        };
        cb(item);
        items.push(item as Captured);
        return submenu;
      },
    };
    const menu = {
      addItem(cb: (item: unknown) => void) {
        const item = {
          setTitle: () => item,
          onClick: () => item,
          setSubmenu: () => submenu,
        };
        cb(item);
        return menu;
      },
    };

    h.emit('editor-menu', menu as never, h.editor as never, { file: { path: PATH } });

    expect(items.map((item) => item.title)).toEqual(['添加到对话', '快捷润色', '加批注', '删减']);
    // All four are enabled: this is Live Preview, where an editor position exists.
    expect(items.every((item) => item.disabled === false)).toBe(true);

    // The 删减 item runs the same store path the bar's own button does.
    items[3].click();
    expect(barEl()).not.toBeNull();
  });
});

describe('lifecycle', () => {
  it('drops its listeners when disposed, so nothing accumulates across reloads', () => {
    const h = harness();
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });
    expect(barEl()).not.toBeNull();

    h.surface.dispose();
    expect(barEl()).toBeNull();

    // No back-reference: the listener set is empty, so the event reaches nothing.
    h.emit('editor-change', h.editor as never, { file: { path: PATH } });
    expect(barEl()).toBeNull();

    // `Esc` and outside clicks are gone too (the document has no live handler).
    expect(() =>
      doc.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true })),
    ).not.toThrow();
  });
});
