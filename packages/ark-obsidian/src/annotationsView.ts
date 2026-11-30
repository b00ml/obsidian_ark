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
import type { AnnotationOpenCounts } from './annotationsCache';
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

  private annotations: AnnotationView[] = [];
  private notePath: string | null = null;
  private busy = false;
  private readonly prompt: PageCommentPrompt;

  constructor(
    private readonly app: AnnotationsViewApp,
    private readonly getSettings: () => ArkSettings,
    prompt?: PageCommentPrompt,
    /**
     * The plugin's shared tallies. Every list answer is absorbed here, so the number the badge
     * shows and the number the next chat request carries can never disagree.
     */
    private readonly counts: AnnotationOpenCounts | null = null,
  ) {
    this.prompt = prompt ?? obsidianPrompt(app);
  }

  /** The note this tab follows, as the workspace reports it. */
  get activePath(): string | null {
    return this.app.workspace.getActiveFile()?.path ?? null;
  }

  /** How many remarks still wait on the note in front of the user (the tab badge). */
  openCount(): number {
    if (this.counts !== null) return this.counts.countFor(this.notePath);
    return 0;
  }

  async onOpen(): Promise<void> {
    await this.refresh();
  }

  /**
   * Refresh the shared tallies without touching the panel.
   *
   * The chat request reports this note's open-remark count whether or not the `批注` tab has
   * ever been opened, so the count has to be learned on a note switch too. This is the cheap
   * half of `refresh()`: one request, absorbed into the cache, no DOM. It never blocks anything —
   * until it answers, the cache reports what it already knew.
   */
  async refreshCounts(): Promise<void> {
    this.notePath = this.activePath;
    if (this.notePath === null) {
      this.counts?.forget();
      return;
    }
    const settings = this.getSettings();
    try {
      this.counts?.absorb(
        await fetchAnnotations(settings.serverUrl, settings.token, {
          path: this.notePath,
          status: 'open',
        }),
      );
    } catch {
      // A count nobody could read is 0, which is what the badge shows anyway; the panel's own
      // refresh is where a connection problem gets reported.
    }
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
      // No note: no tally to keep. A leftover count would be the previous note's.
      this.counts?.forget();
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
      // the tab needs no second request just to paint its badge. The same answer feeds the
      // plugin's cache, which is what the next chat request reads.
      this.counts?.absorb(payload);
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
    });
  }
}
