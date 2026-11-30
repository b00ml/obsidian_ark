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

import { Modal, Notice } from 'obsidian';
import type { AnnotationView } from '../../ark-ui/src/index';
import {
  createAnnotation,
  fetchAnnotations,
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
  /**
   * `定位` from a card. The shell wires this to the editor; the view itself never knows which one
   * is open. Returns whether the jump landed, so a miss can be reported instead of looking done.
   */
  onLocate: (annotation: AnnotationView) => boolean = () => false;
  /**
   * The load just finished. The editor layer reads this list instead of repeating the request:
   * one source of truth per note, so a tab badge and an underline can never disagree.
   */
  onLoaded: (notePath: string | null, annotations: readonly AnnotationView[]) => void = () => {};

  /**
   * The remark an editor underline just sent us: switching to this tab must scroll its row into
   * view and highlight it. Null means "nothing to jump to" — the tab renders plainly.
   */
  private highlightId: string | null = null;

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

  /** The list as last loaded; the editor layer reads it instead of asking the server again. */
  get items(): readonly AnnotationView[] {
    return this.annotations;
  }

  /** The note `items` belongs to — which is not necessarily the active note mid-switch. */
  get loadedPath(): string | null {
    return this.notePath;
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

  /** Show a new tab for a remark whose underline was clicked in the editor. */
  async highlight(annotationId: string): Promise<void> {
    this.highlightId = annotationId;
    await this.refresh();
    this.revealHighlighted();
  }

  async refresh(): Promise<void> {
    this.problem = '';
    this.notePath = this.activePath;
    if (this.notePath === null) {
      this.annotations = [];
      this.openCounts = {};
      this.render();
      this.onLoaded(null, []);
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
    this.revealHighlighted();
    // Hand the list to the editor layer: the underlines and the badge must describe the same
    // remarks, and a second request could answer differently (a write landed in between).
    this.onLoaded(this.notePath, this.annotations);
  }

  /**
   * Bring the highlighted row into view (and give it focus, so a screen reader reads it).
   *
   * Deliberately a no-op when the tab is not mounted or the remark is no longer in the list: the
   * id may have been resolved or deleted between the click and the load, and scrolling to a row
   * that does not exist is not an error worth reporting.
   */
  private revealHighlighted(): void {
    const id = this.highlightId;
    if (id === null) return;
    const row = this.rowFor(id);
    if (row === null) {
      // Keep the id: a later render (the load that is still in flight) may carry the row.
      return;
    }
    row.scrollIntoView({ block: 'nearest' });
    row.focus({ preventScroll: true });
  }

  /** The rendered row for one annotation, or null when this tab is not showing it. */
  rowFor(annotationId: string): HTMLElement | null {
    const root = this.host;
    if (root === null) return null;
    for (const row of Array.from(root.querySelectorAll<HTMLElement>('.ark-annotation-row'))) {
      if (row.dataset.annotationId === annotationId) return row;
    }
    return null;
  }

  /** Does the loaded list still contain this remark? (A stale id is not a failure.) */
  has(annotationId: string): boolean {
    return this.annotations.some((annotation) => annotation.id === annotationId);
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
      highlightedId: this.highlightId,
      activeNotePath: this.notePath,
      onAddPage: () => this.addPageAnnotation(),
      onEmptyAction: () => this.addPageAnnotation(),
      onLocate: (annotation) => this.locate(annotation),
    });
  }

  /**
   * A card's `定位`: the editor scrolls to the passage and selects it. A miss is reported, not
   * swallowed — "nothing happened" is the one outcome a `定位` button must never produce.
   */
  private locate(annotation: AnnotationView): void {
    if (this.onLocate(annotation)) return;
    new Notice(annotation.drifted === true ? '原文已变动，编辑器里找不到这段。' : '在编辑器里找不到这段原文。');
  }
}
