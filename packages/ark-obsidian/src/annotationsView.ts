/**
 * The `批注` tab: the active note's review remarks, mounted from the shared `AnnotationsPanel`.
 *
 * This shell owns exactly what the shared primitive cannot: which note is active, the HTTP
 * transport, and the prompt a whole-page remark is typed into. Everything visual is
 * `packages/ark-ui` (DESIGN.md §5: 禁止就地手搓).
 *
 * No annotation write here creates a Git commit: `/v1/annotations` writes the managed-area file
 * directly, per ADR 0005. This tab also never touches the note's own bytes.
 */

import { MarkdownView, Modal, Notice } from 'obsidian';
import type { AnnotationView } from '../../ark-ui/src/index';
import { editorTargetOf, type EditorTarget } from './annotationLocate';
import {
  createAnnotation,
  fetchAnnotations,
  migrateAnnotations,
  toAnnotationView,
  type AnnotationAnchor,
  type AnnotationListPayload,
  type AnnotationTag,
} from './annotationsClient';
import { mountAnnotationsPanel } from './primitiveMount';
import type { ArkSettings } from './settings';
import { connectionProblem } from './settings';

/** The editor surface the view needs; `app` is Obsidian's, typed as narrowly as it uses it. */
export interface AnnotationsViewApp {
  workspace: {
    getActiveFile(): { path: string } | null;
    /**
     * The open view of a type, if any. Deliberately untyped in and out: Obsidian's own signature
     * is generic over a view constructor and returns a `View`, and this shell only wants the two
     * members `MarkdownEditorView` names. Narrowing happens once, in `editorViewFor`, so the
     * interface stays assignable from the real `Workspace` without a cast at the call site.
     */
    getActiveViewOfType?(type: unknown): unknown;
  };
}

/** The one part of `MarkdownView` a `定位` needs: an editor that can scroll and select. */
export interface MarkdownEditorView {
  file: { path: string } | null;
  editor: {
    setCursor(pos: { line: number; ch: number }): void;
    /** Not in every published typing; the runtime editor has it (see `chatView.ts:7-11`). */
    scrollIntoView?(range: { from: { line: number; ch: number }; to: { line: number; ch: number } }, center?: boolean): void;
    getLine?(line: number): string;
  };
}

/**
 * Ask the user for a whole-page remark. The default is Obsidian's native modal; a test (or a
 * future `/app` shell) may inject its own, which is why the view takes this as a parameter
 * instead of constructing a `Modal` inline — a modal cannot be driven from jsdom.
 */
export type PageCommentPrompt = (initial: string, done: (comment: string | null) => void) => void;

function obsidianPrompt(app: AnnotationsViewApp): PageCommentPrompt {
  return (initial, done) => {
    const modal = new Modal(app as never);
    modal.onOpen = () => {
      const content = modal.contentEl;
      content.empty();
      content.createEl('h3', { text: '整页批注' });
      const area = content.createEl('textarea');
      area.value = initial;
      area.rows = 4;
      area.style.width = '100%';
      const buttons = content.createDiv({ cls: 'modal-button-container' });
      buttons.createEl('button', { text: '保存', cls: 'mod-cta' }).onclick = () => {
        modal.close();
        done(area.value);
      };
      buttons.createEl('button', { text: '取消' }).onclick = () => {
        modal.close();
        done(null);
      };
    };
    modal.open();
  };
}

export class AnnotationsView {
  /** Element to render into when embedded in the main view; null when used standalone. */
  host: HTMLElement | null = null;
  /** The last failure, so the panel shows it instead of an empty list that looks like success. */
  problem = '';

  private annotations: AnnotationView[] = [];
  private openCounts: Record<string, number> = {};
  private notePath: string | null = null;
  private busy = false;
  private readonly prompt: PageCommentPrompt;

  constructor(
    private readonly app: AnnotationsViewApp,
    private readonly getSettings: () => ArkSettings,
    prompt?: PageCommentPrompt,
  ) {
    this.prompt = prompt ?? obsidianPrompt(app);
  }

  /** The note this tab follows, as the workspace reports it. */
  get activePath(): string | null {
    return this.app.workspace.getActiveFile()?.path ?? null;
  }

  /** How many remarks still wait on the note in front of the user (the tab badge). */
  openCount(): number {
    return this.notePath === null ? 0 : this.openCounts[this.notePath] ?? 0;
  }

  async onOpen(): Promise<void> {
    await this.refresh();
  }

  /**
   * The workspace moved to another note, or the note was renamed (the response names the note
   * it is about, so a stale path cannot linger).
   */
  async onActiveNoteChanged(): Promise<void> {
    await this.refresh();
  }

  async refresh(): Promise<void> {
    this.problem = '';
    this.notePath = this.activePath;
    if (this.notePath === null) {
      this.annotations = [];
      this.openCounts = {};
      this.render();
      return;
    }
    const settings = this.getSettings();
    try {
      const payload: AnnotationListPayload = await fetchAnnotations(
        settings.serverUrl,
        settings.token,
        { path: this.notePath, status: 'open' },
      );
      this.annotations = payload.annotations.map(toAnnotationView);
      // The badge counts every open remark on this note; the response carries the tallies, so
      // the tab needs no second request just to paint its badge.
      this.openCounts = payload.open_counts;
    } catch (error) {
      this.annotations = [];
      this.problem = connectionProblem(error, settings);
    }
    this.render();
  }

  /** `+ 整页`: type a remark about the whole note, then store it and reload. */
  addPageAnnotation(): void {
    if (this.notePath === null) {
      new Notice('没有打开的笔记。');
      return;
    }
    this.prompt('', (comment) => {
      if (comment === null) return; // cancelled: store nothing
      void this.create({ scope: 'page', tag: 'idea', comment });
    });
  }

  /**
   * `定位`: bring the remark's range into view, selecting the passage when it still exists.
   *
   * A drifted remark's range is the section the server fell back to, so it is scrolled to but
   * never selected — selecting lines whose text is no longer the original would tell the user
   * "this is the sentence you annotated" when it is not. When the note is not the one in the
   * editor the button says so instead of silently scrolling the wrong file.
   */
  locate(annotation: AnnotationView): void {
    const target = editorTargetOf(annotation);
    if (target === null) {
      new Notice('这条批注没有可定位的位置。');
      return;
    }
    const view = this.editorViewFor(annotation.note_path);
    if (view === null) {
      new Notice('请先在编辑器里打开这篇笔记。');
      return;
    }
    moveEditorTo(view, target);
  }

  /** The open editor for `notePath`, or null when that note is not what the editor shows. */
  private editorViewFor(notePath: string): MarkdownEditorView | null {
    const look = this.app.workspace.getActiveViewOfType;
    if (typeof look !== 'function') return null;
    return editorViewOf(look.call(this.app.workspace, MarkdownView), notePath);
  }

  /**
   * The workspace renamed a note: carry its annotations to the new path.
   *
   * Called from `vault.on('rename')` through the main view, which owns the listener. A failure
   * is reported, never swallowed — an annotation file left behind is the orphan this exists to
   * prevent, and the user should know it happened.
   */
  async migrate(fromPath: string, toPath: string): Promise<void> {
    const settings = this.getSettings();
    try {
      await migrateAnnotations(settings.serverUrl, settings.token, { fromPath, toPath });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      this.problem = `批注迁移失败：${message}`;
      new Notice(this.problem);
      this.render();
      return;
    }
    // The note's own path changed, so a tab following the active note must reload.
    await this.refresh();
  }

  /** Store one remark on this note and reload the list; a failure is shown, never swallowed. */
  async create(body: {
    scope: 'page' | 'selection';
    tag: AnnotationTag;
    comment?: string;
    anchor?: AnnotationAnchor | null;
  }): Promise<void> {
    if (this.notePath === null) {
      new Notice('没有打开的笔记。');
      return;
    }
    if (this.busy) return;
    this.busy = true;
    this.problem = '';
    const settings = this.getSettings();
    try {
      const input: Parameters<typeof createAnnotation>[2] = {
        path: this.notePath,
        scope: body.scope,
        tag: body.tag,
      };
      if (body.anchor !== undefined && body.anchor !== null) input.anchor = body.anchor;
      if (body.comment !== undefined) input.comment = body.comment;
      await createAnnotation(settings.serverUrl, settings.token, input);
      await this.refresh();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      this.problem = `保存失败：${message}`;
      new Notice(this.problem);
      this.render();
    } finally {
      this.busy = false;
    }
  }

  private render(): void {
    const root = this.host;
    if (root === null) return;
    root.empty();
    root.addClass('ark-annotations-view');
    if (this.problem !== '') {
      root.createEl('p', { text: this.problem, cls: 'mod-warning' });
      return;
    }
    if (this.notePath === null) {
      root.createEl('p', { text: '还没有打开的笔记。', cls: 'ark-annotations-idle' });
      return;
    }
    mountAnnotationsPanel(root, {
      annotations: this.annotations,
      scope: 'page',
      activeNotePath: this.notePath,
      onAddPage: () => this.addPageAnnotation(),
      onEmptyAction: () => this.addPageAnnotation(),
      onLocate: (annotation) => this.locate(annotation),
    });
  }
}

/**
 * Narrow whatever Obsidian handed back to the one editor surface `定位` uses, or refuse it.
 *
 * The workspace returns a `View`, and nothing about the type says it is a Markdown editor with a
 * `file` and an `editor`. Checking for the two members here keeps that single unchecked step in
 * one function, instead of a cast at every call site or a crash on a non-Markdown view.
 */
export function editorViewOf(
  candidate: unknown,
  notePath: string,
): MarkdownEditorView | null {
  if (candidate === null || typeof candidate !== 'object') return null;
  const view = candidate as Partial<MarkdownEditorView>;
  const path = view.file?.path;
  if (typeof path !== 'string' || path !== notePath) return null;
  if (view.editor === undefined || typeof view.editor.setCursor !== 'function') return null;
  return view as MarkdownEditorView;
}

/**
 * Put the editor on `target`: select the passage, or only scroll to a fallback range.
 *
 * `setCursor` is what makes the selection real (the editor's own `scrollIntoView` only moves the
 * viewport), so a `passage` target does both and a `section` target does neither — it scrolls,
 * which is all a section can honestly offer. Line numbers are 1-based on the server and 0-based
 * in CodeMirror, which is the one conversion this function exists to keep in one place.
 */
export function moveEditorTo(view: MarkdownEditorView, target: EditorTarget): void {
  const from = { line: target.start - 1, ch: 0 };
  const lastLine = target.end - 1;
  const to = { line: lastLine, ch: view.editor.getLine?.(lastLine)?.length ?? 0 };
  if (target.kind === 'passage') {
    view.editor.setCursor(from);
  }
  view.editor.scrollIntoView?.({ from, to }, true);
}
