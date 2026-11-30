/**
 * The Obsidian half of the inline-annotation layer: which note, which editor, and where to jump.
 *
 * `annotationUnderlines.ts` owns the rules (what deserves a line) and `annotationEditor.ts` owns
 * the CM6 extension and the position math. This file is the only one that knows about workspace
 * events, leaves and the HTTP client — the same three concerns the `批注` tab's shell owns, kept
 * here so both halves read the same annotation list.
 *
 * Lifecycle is explicit rather than implicit: `start()` registers the workspace casts, `stop()`
 * releases them and empties the store. Registering twice is a no-op and `stop()` twice is safe,
 * so a plugin reload cannot accumulate listeners. The per-editor side is the CM6 extension's own
 * `destroy()`, which detaches its store subscription.
 */

import type { EventRef } from 'obsidian';
import { fetchAnnotations } from './annotationsClient';
import { AnnotationUnderlineStore, type UnderlineCandidate } from './annotationUnderlines';
import { locateSelection, type EditorPoint, type EditorPort } from './annotationEditor';
import type { ArkSettings } from './settings';

/**
 * The Obsidian `Editor` as far as `定位` is concerned.
 *
 * Structural, not nominal: the real `Editor` satisfies it as-is, and so does a three-line double
 * in a test. Nothing here needs Obsidian's prototype chain.
 */
export interface EditorLike {
  lineCount(): number;
  getLine(line: number): string;
  scrollIntoView(range: { from: EditorPoint; to: EditorPoint }, center?: boolean): void;
  setSelection(anchor: EditorPoint, head?: EditorPoint): void;
  focus(): void;
}

/** A markdown leaf, as far as this module is concerned: a note and its live editor. */
export interface MarkdownSurface {
  file?: { path?: string } | null;
  editor?: EditorLike | null;
}

/** The workspace surface this module uses, named so a test can hand in a plain object. */
export interface AnnotationEditorWorkspace {
  getActiveFile(): { path: string } | null;
  /** Deliberately `unknown`: the caller decides which view shape it is looking at. */
  getActiveViewOfType(type: unknown): unknown;
  getLeavesOfType(viewType: string): ReadonlyArray<{ view?: unknown }>;
  /** The three events are subscribed by name; `EventRef` is Obsidian's own handle. */
  on(name: string, callback: () => unknown): EventRef;
  offref(ref: EventRef): void;
}

/** The vault surface: the one event that can move the note being annotated. */
export interface AnnotationEditorVault {
  on(name: string, callback: () => unknown): EventRef;
  offref(ref: EventRef): void;
}

/** The vault surface: the one event that can move the note being annotated. */
export interface AnnotationEditorVault {
  on(name: 'rename', callback: () => unknown): EventRef;
  offref(ref: EventRef): void;
}

export interface AnnotationEditorApp {
  workspace: AnnotationEditorWorkspace;
  vault: AnnotationEditorVault;
}

/** What `定位` needs from an annotation: where it is and what it says. */
export interface LocatableAnnotation {
  note_path?: string;
  line_range?: readonly number[] | null;
  anchor?: { exact?: string } | null;
}

/** A leaf that can serve `定位`, or null. Kept structural so a test double is a plain object. */
function asMarkdownSurface(view: unknown): (MarkdownSurface & { editor: EditorLike }) | null {
  if (view === null || typeof view !== 'object') return null;
  const candidate = view as MarkdownSurface;
  const editor = candidate.editor;
  if (editor === null || editor === undefined) return null;
  if (typeof editor.lineCount !== 'function' || typeof editor.getLine !== 'function') return null;
  if (typeof editor.setSelection !== 'function' || typeof editor.focus !== 'function') return null;
  return candidate as MarkdownSurface & { editor: EditorLike };
}

/** The path a surface is showing, or null. */
function pathOf(surface: MarkdownSurface | null): string | null {
  const path = surface?.file?.path;
  return typeof path === 'string' && path !== '' ? path : null;
}

/**
 * The whole editor-side state of the annotation feature.
 *
 * One instance per plugin, shared by every open editor: `store` is what the CM6 extension reads,
 * and it is the reason switching notes cannot paint one note's ranges over another's text — the
 * store names the note, and an editor whose note differs paints nothing.
 */
export class AnnotationEditorSync {
  /** The source of truth the registered extension repaints from. */
  readonly store = new AnnotationUnderlineStore();

  /**
   * Where a clicked underline goes. The main view assigns this while it is open and clears it on
   * close, exactly like `pluginViews.onAttachToChat`; with no main view open there is nowhere to
   * jump, so the no-op default is the honest behaviour.
   */
  onSelectAnnotation: (annotationId: string) => void = () => {};

  private refs: EventRef[] = [];
  /** Monotonic token: only the newest load may write, so a slow response cannot resurrect a note. */
  private loadToken = 0;

  constructor(
    private readonly app: AnnotationEditorApp,
    private readonly getSettings: () => ArkSettings,
  ) {}

  /** Begin following the active note. Idempotent — a second call registers nothing. */
  start(): void {
    if (this.refs.length > 0) return;
    const { workspace, vault } = this.app;
    this.refs = [
      workspace.on('file-open', () => void this.refresh()),
      workspace.on('active-leaf-change', () => void this.refresh()),
      // A rename moves the note's annotations (ticket 03 migrates them server-side); re-reading
      // is what makes the old path's underlines disappear instead of lingering on the new note.
      vault.on('rename', () => void this.refresh()),
    ];
  }

  /** Stop following the note and drop everything painted. Safe to call more than once. */
  stop(): void {
    for (const ref of this.refs) this.app.workspace.offref(ref);
    this.refs = [];
    // Any load still in flight must not write after this.
    this.loadToken += 1;
    this.store.clear();
    this.onSelectAnnotation = () => {};
  }

  /** How many workspace listeners are live — the observable behind "no listener residue". */
  get listenerCount(): number {
    return this.refs.length;
  }

  /**
   * Load the active note's open annotations into the store.
   *
   * A failed request empties this note's underlines rather than keeping the previous note's: a
   * line that cannot be justified against the note in front is worse than no line.
   */
  async refresh(): Promise<void> {
    const path = this.app.workspace.getActiveFile()?.path ?? null;
    const token = (this.loadToken += 1);
    if (path === null) {
      this.store.clear();
      return;
    }
    const settings = this.getSettings();
    let candidates: readonly UnderlineCandidate[] = [];
    try {
      const payload = await fetchAnnotations(settings.serverUrl, settings.token, {
        path,
        status: 'open',
      });
      candidates = payload.annotations;
    } catch {
      candidates = [];
    }
    if (token !== this.loadToken) return; // a newer load owns the store now
    this.store.set(path, candidates);
  }

  /** The `批注` tab loaded its own list: reuse it instead of asking the server a second time. */
  adopt(notePath: string | null, candidates: readonly UnderlineCandidate[]): void {
    this.loadToken += 1;
    if (notePath === null) this.store.clear();
    else this.store.set(notePath, candidates);
  }

  /** A remark was clicked in the editor: hand the id to whatever can show it. */
  select(annotationId: string): void {
    this.onSelectAnnotation(annotationId);
  }

  /**
   * The editor to jump in for `notePath`: the active markdown view when it shows that note,
   * otherwise any open markdown leaf that does. The second case is the real one — clicking `定位`
   * gives the 批注 tab focus, so the active view is no longer the editor.
   */
  private markdownViewFor(notePath?: string): (MarkdownSurface & { editor: EditorLike }) | null {
    const wanted = notePath ?? this.app.workspace.getActiveFile()?.path ?? null;
    const active = asMarkdownSurface(this.app.workspace.getActiveViewOfType(null));
    if (active !== null && (wanted === null || pathOf(active) === wanted)) return active;
    for (const leaf of this.app.workspace.getLeavesOfType('markdown')) {
      const surface = asMarkdownSurface(leaf.view);
      if (surface === null) continue;
      if (wanted === null || pathOf(surface) === wanted) return surface;
    }
    return null;
  }

  /**
   * The panel's `定位`: scroll the editor to the annotation's range and select the passage.
   *
   * Returns false when no editor shows that note, or the range is not in this document (a stale
   * response) — the caller decides whether to say so. Never clamps: jumping to a corrected
   * approximation would point at the wrong sentence with confidence.
   */
  locate(annotation: LocatableAnnotation): boolean {
    const view = this.markdownViewFor(annotation.note_path);
    if (view === null) return false;
    const port = editorPort(view.editor);
    const range = locateSelection(
      port.lines(),
      annotation.line_range,
      annotation.anchor?.exact ?? null,
    );
    if (range === null) return false;
    port.reveal(range);
    return true;
  }
}

/**
 * Obsidian's `Editor` as the two things `定位` needs.
 *
 * `lines()` reads the live buffer line by line instead of splitting `getValue()`: a note ending
 * in a newline would otherwise report one line too many, and a line count is exactly what the
 * range validation compares against.
 */
export function editorPort(editor: EditorLike): EditorPort {
  return {
    lines: () => {
      const count = editor.lineCount();
      const lines: string[] = [];
      for (let line = 0; line < count; line += 1) lines.push(editor.getLine(line));
      return lines;
    },
    reveal: (range) => {
      // Scroll first: `setSelection` moves the cursor, and scrolling afterwards would centre on a
      // position the user has not seen yet.
      editor.scrollIntoView({ from: range.from, to: range.to }, true);
      editor.setSelection(range.from, range.to);
      editor.focus();
    },
  };
}
