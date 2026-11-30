/**
 * The thin CodeMirror 6 layer: open annotations as soft underlines, and `瀹氫綅` as a selection.
 *
 * Everything here is either a pure function over line numbers or a plain CM6 `ViewPlugin`; no
 * `obsidian` import at all. That split is deliberate 鈥?the rules that decide *what* to underline
 * and *what* to select are testable without an Obsidian runtime, and the same module would work in
 * a standalone CM6 editor (Spec 5's `/app`).
 *
 * Two API facts this file depends on, both established before writing it:
 *  - `obsidian` re-exports `editorInfoField` (the editor's own `{ file }` state) but not
 *    `Decoration`/`ViewPlugin`; those come from the CM6 packages, which `esbuild.config.mjs`
 *    already declares external, so Obsidian's copies are used at runtime.
 *  - a mark decoration may span line breaks (CM6 splits it per line), but a zero-length mark has
 *    nothing to paint, so empty lines are skipped rather than decorated.
 */

import { StateEffect, type StateField } from '@codemirror/state';
import {
  Decoration,
  ViewPlugin,
  type DecorationSet,
  type EditorView,
  type ViewUpdate,
} from '@codemirror/view';
import {
  UNDERLINE_CLASS,
  annotationUnderlines,
  type AnnotationUnderlineStore,
} from './annotationUnderlines';

/** A repaint request that changes no document text: how a store update reaches a live editor. */
const refreshEffect = StateEffect.define<null>();

/** The only thing this module reads off the host's editor state: which note this editor shows. */
function notePathOf(context: unknown): string | null {
  if (context === null || context === undefined) return null;
  const file = (context as { file?: unknown }).file;
  if (file === null || file === undefined) return null;
  const path = (file as { path?: unknown }).path;
  return typeof path === 'string' && path !== '' ? path : null;
}

export interface AnnotationEditorOptions {
  /** The one place underlines come from; shared by every open editor. */
  store: AnnotationUnderlineStore;
  /**
   * The host's editor鈫抧ote state field 鈥?Obsidian's `editorInfoField`. Typed as `any` because the
   * CM6 `StateField<T>` is invariant in `T` and Obsidian's field carries its own `T`; this module
   * only ever reads `{ file: { path } }` off it, which `notePathOf` narrows structurally.
   */
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  noteField: StateField<any>;
  /** The remark a user clicked; the shell decides where to take it. */
  onSelect?: (annotationId: string) => void;
}

/** The decorations one editor should show right now. */
function buildDecorations(
  view: EditorView,
  store: AnnotationUnderlineStore,
  noteField: StateField<unknown>,
): DecorationSet {
  // Both halves must agree: the editor's note is the note whose line numbers we hold. Without
  // this, switching notes would paint the previous note's ranges over this note's text.
  const editorPath = notePathOf(view.state.field(noteField, false));
  if (editorPath === null || editorPath !== store.notePath) return Decoration.none;

  const doc = view.state.doc;
  const underlines = annotationUnderlines(store.candidates, doc.lines);
  if (underlines.length === 0) return Decoration.none;

  const ranges = [];
  for (const underline of underlines) {
    const from = doc.line(underline.startLine).from;
    const to = doc.line(underline.endLine).to;
    if (from >= to) continue; // an empty line has no text to underline
    ranges.push(
      Decoration.mark({
        class: underline.className,
        // The click handler and the panel both address a remark by its id, never by index.
        attributes: { 'data-annotation-id': underline.id },
      }).range(from, to),
    );
  }
  if (ranges.length === 0) return Decoration.none;
  return Decoration.set(ranges, true);
}

class AnnotationUnderlines {
  decorations: DecorationSet;
  private readonly detach: () => void;
  private destroyed = false;
  /** The note the current decorations were computed for, so a note switch rebuilds them. */
  private notePath: string | null;

  constructor(
    private readonly view: EditorView,
    private readonly options: AnnotationEditorOptions,
  ) {
    this.notePath = notePathOf(view.state.field(options.noteField, false));
    this.decorations = buildDecorations(view, options.store, options.noteField);
    // One listener per live editor, detached in `destroy()`. That detach is the whole guarantee
    // behind "closing a note leaves no listener behind".
    this.detach = options.store.subscribe(() => this.scheduleRepaint());
  }

  update(update: ViewUpdate): void {
    const refreshed = update.transactions.some((transaction) =>
      transaction.effects.some((effect) => effect.is(refreshEffect)),
    );
    if (refreshed) {
      // The annotation set (or the note) changed: the stored line numbers are authoritative again.
      this.notePath = notePathOf(update.state.field(this.options.noteField, false));
      this.decorations = buildDecorations(this.view, this.options.store, this.options.noteField);
      return;
    }
    if (update.docChanged) {
      // Typing above a remark must not make its underline jump to a stale line. Mapping keeps the
      // decoration attached to the text it was drawn on (CM6's own rule for unchanged documents),
      // and the next store update 鈥?the re-fetch after a save 鈥?re-derives it from the server's
      // relocated range. A viewport move changes no text, so it needs no work at all.
      this.decorations = this.decorations.map(update.changes);
    }
    // Obsidian reuses one editor when a split shows another note; the note field changes without
    // the document necessarily changing, and one note's line numbers must never paint on another.
    const notePath = notePathOf(update.state.field(this.options.noteField, false));
    if (notePath !== this.notePath) {
      this.notePath = notePath;
      this.decorations = buildDecorations(this.view, this.options.store, this.options.noteField);
    }
  }

  /** Ask CM6 to run one more `update()`, without touching the note's text. */
  private scheduleRepaint(): void {
    if (this.destroyed) return;
    this.view.dispatch({ effects: refreshEffect.of(null) });
  }

  destroy(): void {
    this.destroyed = true;
    this.detach();
  }
}

/**
 * The editor extension the plugin registers once: underlines on every open markdown editor.
 *
 * Registered through `Plugin.registerEditorExtension`, so Obsidian tears it down on unload; the
 * store subscription is released by `destroy()`, which CM6 calls when the editor goes away.
 */
export function annotationUnderlineExtension(options: AnnotationEditorOptions) {
  return ViewPlugin.fromClass(
    class extends AnnotationUnderlines {
      constructor(view: EditorView) {
        super(view, options);
      }
    },
    {
      decorations: (value) => value.decorations,
      eventHandlers: {
        click: (event, view) => {
          const target = event.target as HTMLElement | null;
          const element = target?.closest?.(`.${UNDERLINE_CLASS}`) as HTMLElement | null;
          if (!element) return false;
          const id = element.getAttribute('data-annotation-id');
          if (!id) return false;
          if (!view.state.field(options.noteField, false)) return false;
          options.onSelect?.(id);
          return true;
        },
      },
    },
  );
}

/** A 0-based line/character position, shaped exactly like Obsidian's `EditorPosition`. */
export interface EditorPoint {
  line: number;
  ch: number;
}

/**
 * The one editor surface `瀹氫綅` needs, and nothing else.
 *
 * Narrow on purpose: `AnnotationEditorSync` is where the "which editor, what range" rules live,
 * and those rules are only testable if the editor is a value it can be handed. The Obsidian
 * `Editor` satisfies this interface as-is, so the host adapter is a pass-through.
 */
export interface EditorPort {
  /** Every line of the note being edited, in document order. */
  lines(): string[];
  /** Bring a range into view, then select it and give the editor focus. */
  reveal(range: { from: EditorPoint; to: EditorPoint }): void;
}

/**
 * The selection that covers an annotation's passage: whole lines, narrowed to the anchor's text.
 *
 * `lines` is the document's text, one entry per line. The narrowing matters 鈥?a review remark is
 * about a phrase, not its whole paragraph, so selecting the sentence the user pointed at is what
 * "瀹氫綅" promises. When the passage cannot be found (a stale anchor, or a note edited since), the
 * whole line range is selected rather than nothing: the reader still lands on the right place.
 *
 * Returns null when the range cannot exist in this document, which is the same rule the
 * underlines use 鈥?an invalid range is a fact about a stale response, not something to clamp.
 */
export function locateSelection(
  lines: readonly string[],
  range: readonly number[] | null | undefined,
  exact?: string | null,
): { from: EditorPoint; to: EditorPoint } | null {
  if (!Array.isArray(range) || range.length !== 2) return null;
  const [startLine, endLine] = range as readonly number[];
  if (!Number.isInteger(startLine) || !Number.isInteger(endLine)) return null;
  if (startLine < 1 || endLine < startLine || endLine > lines.length) return null;

  const from: EditorPoint = { line: startLine - 1, ch: 0 };
  const to: EditorPoint = { line: endLine - 1, ch: (lines[endLine - 1] ?? '').length };
  if (typeof exact !== 'string' || exact === '') return { from, to };

  // Offsets are measured against the block the range covers, so a multi-line passage narrows the
  // same way a single-line one does.
  const block = lines.slice(startLine - 1, endLine).join('\n');
  const at = block.indexOf(exact);
  if (at < 0) return { from, to };
  return { from: pointAtOffset(lines, startLine, at), to: pointAtOffset(lines, startLine, at + exact.length) };
}

/** The line/character position of an offset measured from the start of `firstLine`. */
function pointAtOffset(lines: readonly string[], firstLine: number, offset: number): EditorPoint {
  let line = firstLine;
  let remaining = offset;
  for (;;) {
    const text = lines[line - 1] ?? '';
    if (remaining <= text.length) return { line: line - 1, ch: remaining };
    // Step over this line plus its newline; the next line starts the remaining count afresh.
    remaining -= text.length + 1;
    line += 1;
  }
}
