import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { StateEffect, StateField } from '@codemirror/state';
import { EditorView } from '@codemirror/view';
import { annotationUnderlineExtension, locateSelection } from '../annotationEditor';
import { AnnotationUnderlineStore } from '../annotationUnderlines';

/**
 * The editor extension exercised through a **real** CodeMirror 6 editor.
 *
 * This is the one place a decoration's DOM can be observed without Obsidian: CM6 itself runs fine
 * on jsdom once the handful of layout APIs Node lacks are stubbed (see `installDom`), and a mark
 * decoration becomes a real `span` in the document. What still cannot be asserted here is the
 * *look* — the weight of the line, whether it reads as a review remark rather than a spell-check
 * squiggle. That is the DESIGN.md browser pass.
 */

/** The editor's own note, shaped exactly as Obsidian's `editorInfoField` holds it (`{ file }`). */
interface NoteInfo {
  file: { path: string } | null;
}

/**
 * The double mirrors the real field's shape on purpose. The extension reads `field.file.path`, so
 * a fixture storing `{ path }` directly would pass its own tests and paint nothing in Obsidian.
 */
const noteField = StateField.define<NoteInfo>({
  create: () => ({ file: null }),
  update: (value, transaction) => {
    for (const effect of transaction.effects) {
      if (effect.is(setNote)) return { file: effect.value };
    }
    return value;
  },
});

const setNote = StateEffect.define<{ path: string }>();

let dom: JSDOM;
let host: HTMLElement;
let views: EditorView[];

/**
 * jsdom plus the four globals CM6 reaches for. Node lacks `MutationObserver` for CM6's observer,
 * and jsdom has no layout, so `requestAnimationFrame` is a `setTimeout` — enough for the measure
 * cycle a decoration needs to reach the DOM.
 */
function installDom(): void {
  dom = new JSDOM('<!doctype html><html><body></body></html>', { pretendToBeVisual: true });
  const win = dom.window as unknown as Record<string, unknown> & Window;
  for (const key of [
    'Element', 'HTMLElement', 'Window', 'Node', 'DocumentFragment', 'MutationObserver',
    'Range', 'DOMRect', 'Text', 'NodeList', 'HTMLCollection', 'getComputedStyle',
  ]) {
    if (win[key] !== undefined) (globalThis as Record<string, unknown>)[key] = win[key];
  }
  (globalThis as Record<string, unknown>).window = win;
  (globalThis as Record<string, unknown>).document = win.document;
  (globalThis as Record<string, unknown>).requestAnimationFrame = win.requestAnimationFrame.bind(win);
  win.requestAnimationFrame = win.requestAnimationFrame.bind(win);
  if (win.ResizeObserver === undefined) {
    const stub = class { observe() {} unobserve() {} disconnect() {} };
    win.ResizeObserver = stub as never;
    (globalThis as Record<string, unknown>).ResizeObserver = stub;
  }
  host = win.document.createElement('div');
  win.document.body.append(host);
}

/** Let CM6's measure/update cycle run, since jsdom has no frame clock of its own to drive it. */
async function settle(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 30));
}

interface Harness {
  view: EditorView;
  store: AnnotationUnderlineStore;
  selected: string[];
  /** What the editor's DOM currently paints. */
  marks: () => HTMLElement[];
}

function harness(options: {
  doc: string;
  path?: string | null;
  store?: AnnotationUnderlineStore;
}): Harness {
  const store = options.store ?? new AnnotationUnderlineStore();
  const selected: string[] = [];
  const view = new EditorView({
    doc: options.doc,
    parent: host,
    extensions: [
      noteField,
      annotationUnderlineExtension({
        store,
        noteField,
        onSelect: (id) => selected.push(id),
      }),
    ],
  });
  views.push(view);
  if (options.path !== null) {
    view.dispatch({ effects: setNote.of({ path: options.path ?? NOTE }) });
  }
  return {
    view,
    store,
    selected,
    marks: () => Array.from(host.querySelectorAll<HTMLElement>('.ark-ann-underline')),
  };
}

beforeEach(() => {
  installDom();
  views = [];
});

afterEach(() => {
  for (const view of views) view.destroy();
  views = [];
});

const NOTE = '笔记/长文.md';
/** Lines: 1 `# 标题`, 2 the deletable sentence, 3 blank, 4 `第三段。`, 5 the verify line. */
const DOC = [
  '# 标题',
  '第一段需要删减的句子。',
  '',
  '第三段。',
  '第五段要查证。',
].join('\n');

const OPEN_DELETE = {
  id: 'a-1',
  tag: 'delete',
  status: 'open',
  line_range: [2, 2],
  drifted: false,
};

describe('annotationUnderlineExtension in a real editor', () => {
  it('paints an underline over the passage the server relocated, carrying its id and intent colour', async () => {
    const { store, marks } = harness({ doc: DOC });
    store.set(NOTE, [OPEN_DELETE]);
    await settle();

    const painted = marks();
    expect(painted).toHaveLength(1);
    expect(painted[0].textContent).toBe('第一段需要删减的句子。');
    expect(painted[0].classList.contains('ark-ann-tag-delete')).toBe(true);
    expect(painted[0].getAttribute('data-annotation-id')).toBe('a-1');
  });

  it('paints one span per intent when several remarks share the note', async () => {
    const { store, marks } = harness({ doc: DOC });
    store.set(NOTE, [
      OPEN_DELETE,
      { id: 'a-2', tag: 'verify', status: 'open', line_range: [5, 5], drifted: false },
    ]);
    await settle();

    expect(marks().map((mark) => mark.textContent)).toEqual([
      '第一段需要删减的句子。',
      '第五段要查证。',
    ]);
    expect(marks()[1].classList.contains('ark-ann-tag-verify')).toBe(true);
  });

  it('paints nothing for a drifted remark', async () => {
    const { store, marks } = harness({ doc: DOC });
    store.set(NOTE, [{ ...OPEN_DELETE, drifted: true }]);
    await settle();

    expect(marks()).toHaveLength(0);
  });

  it('paints nothing when no remark is loaded', async () => {
    const { marks } = harness({ doc: DOC });
    await settle();

    expect(marks()).toHaveLength(0);
  });

  it('paints nothing when the editor shows a different note than the loaded one', async () => {
    // The load names 笔记/另一篇.md; this editor is on 笔记/长文.md. The line numbers belong to
    // the other note, so painting them here would underline an unrelated paragraph.
    const { store, marks } = harness({ doc: DOC });
    store.set('笔记/另一篇.md', [OPEN_DELETE]);
    await settle();

    expect(marks()).toHaveLength(0);
  });

  it('repaints on a store change and clears when the store is emptied', async () => {
    const { store, marks } = harness({ doc: DOC });
    store.set(NOTE, [OPEN_DELETE]);
    await settle();
    expect(marks()).toHaveLength(1);

    store.set(NOTE, []);
    await settle();
    expect(marks()).toHaveLength(0);

    store.set(NOTE, [{ ...OPEN_DELETE, id: 'a-3', line_range: [4, 4] }]);
    await settle();
    expect(marks().map((mark) => mark.getAttribute('data-annotation-id'))).toEqual(['a-3']);
    expect(marks()[0].textContent).toBe('第三段。');
  });

  it('skips the empty line between paragraphs instead of drawing a zero-length mark', async () => {
    // Line 3 of the document is blank. A mark over it has nothing to paint, and CM6 rejects an
    // empty mark range outright, so the rule is to skip rather than throw during a repaint.
    const { store, marks } = harness({ doc: DOC });
    store.set(NOTE, [{ ...OPEN_DELETE, id: 'blank', line_range: [3, 3] }]);
    await settle();

    expect(marks()).toHaveLength(0);
  });

  it('keeps the underline attached to its text while the user types above it', async () => {
    const { view, store, marks } = harness({ doc: DOC });
    store.set(NOTE, [OPEN_DELETE]);
    await settle();
    expect(marks()).toHaveLength(1);

    // Insert a new line at the top: the passage moved down one line, and the painted span must
    // still sit on the same words (mapping), not on the line number the server last reported.
    view.dispatch({ changes: { from: 0, insert: '新的一行\n' } });
    await settle();

    expect(marks()).toHaveLength(1);
    expect(marks()[0].textContent).toBe('第一段需要删减的句子。');
  });

  it('re-derives the range from a fresh store on the next load, discarding the mapped guess', async () => {
    const { view, store } = harness({ doc: DOC });
    store.set(NOTE, [OPEN_DELETE]);
    await settle();

    view.dispatch({ changes: { from: 0, insert: '新的一行\n' } });
    await settle();

    // The save finished, the server relocated the remark: the server's range wins again. After
    // one inserted line everything shifted by one, so the remark is now on line 5.
    store.set(NOTE, [{ ...OPEN_DELETE, line_range: [5, 5] }]);
    await settle();

    const painted = Array.from(host.querySelectorAll<HTMLElement>('.ark-ann-underline'));
    expect(painted.map((mark) => mark.textContent)).toEqual(['第三段。']);
  });

  it('reports a clicked underline by id', async () => {
    const { store, selected, marks } = harness({ doc: DOC });
    store.set(NOTE, [OPEN_DELETE]);
    await settle();

    marks()[0].dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }));

    expect(selected).toEqual(['a-1']);
  });

  it('ignores a click that lands outside any underline', async () => {
    const { store, selected } = harness({ doc: DOC });
    store.set(NOTE, [OPEN_DELETE]);
    await settle();

    const line = host.querySelector('.cm-line');
    line?.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }));

    expect(selected).toEqual([]);
  });

  it('detaches its store listener when the editor goes away, and re-opening does not accumulate', async () => {
    // The residue rule, measured on the observable that actually leaks: the store's listener set.
    const store = new AnnotationUnderlineStore();
    expect(store.listenerCount).toBe(0);

    const first = harness({ doc: DOC, store });
    expect(store.listenerCount).toBe(1);

    first.view.destroy();
    expect(store.listenerCount).toBe(0);

    // Open/close five times: still exactly one listener while open, zero when closed.
    for (let round = 0; round < 5; round += 1) {
      const opened = harness({ doc: DOC, store });
      expect(store.listenerCount).toBe(1);
      opened.view.destroy();
      expect(store.listenerCount).toBe(0);
    }
  });

  it('leaves no painted underline behind after the editor is destroyed', async () => {
    const { view, store } = harness({ doc: DOC });
    store.set(NOTE, [OPEN_DELETE]);
    await settle();
    expect(host.querySelectorAll('.ark-ann-underline').length).toBe(1);

    view.destroy();
    await settle();

    expect(host.querySelectorAll('.ark-ann-underline')).toHaveLength(0);
  });
});

describe('locateSelection', () => {
  /** 0-based lines; `第一段需要删减的句子。` is 11 characters. */
  const LINES = ['# 标题', '第一段需要删减的句子。', '', '第三段。'];

  it('narrows a single-line range to the anchored phrase inside it', () => {
    const range = locateSelection(LINES, [2, 2], '需要删减的句子');

    expect(range).toEqual({ from: { line: 1, ch: 3 }, to: { line: 1, ch: 10 } });
  });

  it('falls back to the whole line when the phrase is no longer in it', () => {
    const range = locateSelection(LINES, [2, 2], '已经被改掉的句子');

    expect(range).toEqual({ from: { line: 1, ch: 0 }, to: { line: 1, ch: 11 } });
  });

  it('selects whole lines when the anchor carries no passage', () => {
    const range = locateSelection(LINES, [1, 2], null);

    expect(range).toEqual({ from: { line: 0, ch: 0 }, to: { line: 1, ch: 11 } });
  });

  it('walks a multi-line passage across the line break the anchor spans', () => {
    // The block is "第一段…\n\n第三段。": `第三段` starts two characters past the first line's end,
    // which is the newline plus the blank line.
    const range = locateSelection(LINES, [2, 4], '第三段');

    expect(range).toEqual({ from: { line: 3, ch: 0 }, to: { line: 3, ch: 3 } });
  });

  it('reports no range for a document that cannot hold it', () => {
    expect(locateSelection(LINES, [5, 5], 'x')).toBeNull();
    expect(locateSelection(LINES, [3, 2], 'x')).toBeNull();
    expect(locateSelection(LINES, [0, 1], 'x')).toBeNull();
    expect(locateSelection(LINES, null, 'x')).toBeNull();
    expect(locateSelection(LINES, [1], 'x')).toBeNull();
  });
});
