/**
 * The `批注` tab: the note's review remarks, mounted from the shared `AnnotationsPanel`.
 *
 * This shell owns exactly what the shared primitive cannot: which note is active, the HTTP
 * transport, the prompt a whole-page remark is typed into, and the replay of the panel's undo
 * steps against the server. Everything visual is `packages/ark-ui` (DESIGN.md §5: 禁止就地手搓).
 *
 * No annotation write here creates a Git commit: `/v1/annotations` writes the managed-area file
 * directly, per ADR 0005. This tab also never touches the note's own bytes.
 *
 * The undo stack itself lives in the panel (it is UI bookkeeping); this shell only knows how to
 * turn one recorded step back into transport calls, which is the half the panel must not own.
 */

import { MarkdownView, Modal, Notice } from 'obsidian';
import type {
  AnnotationEdit,
  AnnotationStatusFilter,
  AnnotationUndoStep,
  AnnotationView,
} from '../../ark-ui/src/index';
import { ANNOTATION_TAG_LABELS } from '../../ark-ui/src/index';
import { editorTargetOf, type EditorTarget } from './annotationLocate';
import {
  clearResolved,
  copyText,
  createAnnotation,
  deleteAnnotation,
  exportAnnotations,
  fetchAnnotations,
  migrateAnnotations,
  toAnchorInput,
  toAnnotationView,
  updateAnnotation,
  type AnnotationAnchor,
  type AnnotationListPayload,
  type AnnotationTag,
} from './annotationsClient';
import type { AnnotationOpenCounts } from './annotationsCache';
import { annotationsPanelMount, renderAnnotationsPanel } from './primitiveMount';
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
  /**
   * Present only when the host hands over the whole `App`, which the `+ 整页` prompt needs: an
   * Obsidian `Modal` must be constructed with the real `App` (its own machinery reads `vault`
   * and layout readiness), so a shell that slices `app` down to `{ workspace }` can still render
   * the panel — it just cannot open the native prompt, and the default prompt falls back to a
   * plain browser prompt rather than throwing inside `open()`.
   */
  vault?: unknown;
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

/**
 * One revision request: the note, and the remarks it is about (one for 单条, all open for 一键).
 *
 * The text is built here rather than in the chat shell because this is the layer holding the
 * annotation list, and it is built as a *user message*, not a hidden instruction: what the Agent
 * is asked to do must be what the transcript shows the user asked for.
 */
export interface ReviseRequest {
  notePath: string;
  /** The remarks to act on, in note order. */
  annotations: readonly AnnotationView[];
  /** The message text that opens the revision turn. */
  prompt: string;
  /** True for `单条让 Agent 改`: exactly one remark in `annotations`. */
  single: boolean;
}

/**
 * The turn request the two buttons send.
 *
 * It names the note, says how many remarks and what kinds, and points at the Skill by name — which
 * is what pre-mounts the annotation toolset before the model's first step (`批注`/`改稿` are the
 * group's declared keywords, and `/revise` mounts the Skill body). It deliberately does not paste
 * the remarks themselves: the model reads them from the vault through `ark_annotations_list`, so
 * the message and the tool cannot disagree about what is being revised.
 */
export function revisePrompt(
  notePath: string,
  annotations: readonly AnnotationView[],
  single: boolean,
): string {
  const count = annotations.length;
  const tags = [...new Set(annotations.map((annotation) => ANNOTATION_TAG_LABELS[annotation.tag]))];
  const kinds = tags.length > 0 ? `（${tags.join('、')}）` : '';
  const head = single
    ? `把这条${kinds}批注改掉：\`${notePath}\``
    : `按批注改稿：\`${notePath}\` 上还有 ${count} 条未解决的批注${kinds}。`;
  return `${head}\n\n/revise ${notePath}`;
}

function obsidianPrompt(app: AnnotationsViewApp): PageCommentPrompt {
  return (initial, done) => {
    // A host that did not hand over the whole `App` cannot build an Obsidian `Modal`: its own
    // machinery reads `vault` and layout readiness, and constructing one with a sliced object
    // throws inside `open()` — which is exactly why this button once looked dead. Falling back to
    // the browser prompt keeps the action working instead of failing silently in the void.
    if (app.vault === undefined) {
      const typed = window.prompt('整页批注', initial);
      done(typed);
      return;
    }
    // The real `App` satisfies the runtime contract; the narrow interface above only describes
    // the part this module reads.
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
   *
   * Null means the shell wired no editor layer at all (a test double, a future shell) — a
   * different fact from a layer that looked and refused, so `locate` can fall back to the
   * workspace itself instead of reporting a miss it never tried to fix.
   */
  onLocate: ((annotation: AnnotationView) => boolean) | null = null;
  /**
   * The load just finished. The editor layer reads this list instead of repeating the request:
   * one source of truth per note, so a tab badge and an underline can never disagree.
   */
  onLoaded: (notePath: string | null, annotations: readonly AnnotationView[]) => void = () => {};

  /**
   * `一键交给 Agent 改稿` / `单条让 Agent 改`: ask the shell to run a revision turn.
   *
   * Null means the shell wired no chat (a test double, a future `/app` shell with its own
   * composer), in which case the buttons are simply not offered rather than clicking into nothing.
   * The view builds the request — it is the layer that knows which note and which remarks — and the
   * shell is the layer that knows how to reach a conversation.
   */
  onRevise: ((request: ReviseRequest) => void) | null = null;

  /**
   * The remark an editor underline just sent us: switching to this tab must scroll its row into
   * view and highlight it. Null means "nothing to jump to" — the tab renders plainly.
   */
  private highlightId: string | null = null;
  /** The note `highlightId` belongs to, so a note switch drops a highlight that would be stale. */
  private highlightNote: string | null = null;
  /** One jump is owed to the user; cleared once the row is actually scrolled to. */
  private pendingReveal = false;

  /** Which dimension the list is narrowed by; both are the panel's, persisted here per view. */
  scope: 'page' | 'all' = 'page';
  statusFilter: AnnotationStatusFilter = 'open';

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

  /**
   * The tallies the panel paints its filter row from.
   *
   * Read from the shared cache rather than a private copy: after a `全部笔记` refresh the cache
   * holds every note's count, and after a `当前页` refresh it holds this note's — which is
   * exactly what the filter row wants, and the same numbers the next chat request carries.
   */
  private get openCounts(): Record<string, number> {
    return this.counts?.snapshot() ?? {};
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

  /**
   * Show a new tab for a remark whose underline was clicked in the editor.
   *
   * `open` is forced: an underline is only ever painted for an open remark, and the editor's click
   * is a request to read *this* one. Naming an id the current filter hides would scroll to nothing.
   */
  async highlight(annotationId: string): Promise<void> {
    this.highlightId = annotationId;
    this.highlightNote = this.activePath;
    this.pendingReveal = true;
    if (this.scope !== 'page') this.scope = 'page';
    if (this.statusFilter === 'resolved') this.statusFilter = 'open';
    await this.refresh();
  }

  /** Narrow the list to one note or the whole vault; a vault-wide list is a read, not a reload. */
  async setScope(scope: 'page' | 'all'): Promise<void> {
    if (this.scope === scope) return;
    this.scope = scope;
    await this.refresh();
  }

  /** Narrow the list by status; the open counts stay whatever they were. */
  async setStatusFilter(status: AnnotationStatusFilter): Promise<void> {
    if (this.statusFilter === status) return;
    this.statusFilter = status;
    await this.refresh();
  }

  async refresh(): Promise<void> {
    this.problem = '';
    this.notePath = this.activePath;
    const wantsNote = this.scope === 'page';
    if (this.notePath === null && wantsNote) {
      this.annotations = [];
      // No note: no tally to keep. A leftover count would be the previous note's.
      this.counts?.forget();
      this.render();
      this.onLoaded(null, []);
      return;
    }
    const settings = this.getSettings();
    try {
      const query: Parameters<typeof fetchAnnotations>[2] = { status: this.statusFilter };
      if (this.notePath !== null) query.path = wantsNote ? this.notePath : undefined;
      const payload: AnnotationListPayload = await fetchAnnotations(
        settings.serverUrl,
        settings.token,
        query,
      );
      this.annotations = payload.annotations.map(toAnnotationView);
      // The badge counts every open remark in scope; the response carries the tallies, so the
      // tab needs no second request just to paint its badge. The same answer feeds the plugin's
      // cache, which is what the next chat request reads — one source, so the badge and
      // `ark.workbench.active_note.open_annotations_count` cannot disagree.
      this.counts?.absorb(payload);
    } catch (error) {
      this.annotations = [];
      this.problem = connectionProblem(error, settings);
    }
    this.render();
    this.afterLoad();
    // Hand the open remarks on the active note to the editor layer. The editor's question is
    // "which passages on this note still need work", which is not the panel's filter: a writer
    // looking at 已解决 still sees the underlines of what is left to do, so the list is narrowed
    // to `open` here rather than reused as-is. A vault-wide list answers a different question
    // entirely and is never adopted, or it would paint another note's line numbers on this one.
    if (this.scope === 'page' && this.notePath !== null) {
      this.onLoaded(
        this.notePath,
        this.annotations.filter((annotation) => annotation.status === 'open'),
      );
    }
  }

  /** Post-render bookkeeping: drop a highlight that belongs to another note, then reveal. */
  private afterLoad(): void {
    if (this.highlightNote !== null && this.highlightNote !== this.notePath) {
      // The marked remark belongs to the note we just left; its row is not on screen any more.
      this.highlightId = null;
      this.highlightNote = null;
      this.pendingReveal = false;
    }
    this.revealHighlighted();
  }

  /**
   * Bring the highlighted row into view (and give it focus, so a screen reader reads it).
   *
   * Runs once per explicit jump (`pendingReveal`), not on every repaint: a write elsewhere in the
   * panel must not yank the list back to a row the user has since scrolled away from. A no-op when
   * the tab is unmounted or the remark is gone — the id may have been resolved or deleted between
   * the click and the load, and that is not an error worth reporting.
   */
  private revealHighlighted(): void {
    const id = this.highlightId;
    if (id === null || !this.pendingReveal) return;
    const row = this.rowFor(id);
    if (row === null) {
      // Keep the pending reveal: the load that carries this row may still be in flight.
      return;
    }
    row.scrollIntoView({ block: 'nearest' });
    row.focus({ preventScroll: true });
    this.pendingReveal = false;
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

  /**
   * `定位`: bring the remark's range into view, selecting the passage when it still exists.
   *
   * A drifted remark's range is the section the server fell back to, so it is scrolled to but
   * never selected — selecting lines whose text is no longer the original would tell the user
   * "this is the sentence you annotated" when it is not. When the note is not the one in the
   * editor the button says so instead of silently scrolling the wrong file.
   *
   * A live remark first asks the editor layer (`onLocate`), which narrows the range onto the
   * exact text within its lines and walks the leaves if the note is open but not in front —
   * a placement rule the shell already owns for the underline click, so it is not repeated here.
   * The workspace lookup below is the fallback for a shell built without that layer.
   */
  locate(annotation: AnnotationView): void {
    const target = editorTargetOf(annotation);
    if (target === null) {
      new Notice('这条批注没有可定位的位置。');
      return;
    }
    if (target.kind === 'passage' && this.onLocate !== null) {
      // The layer looked: a false is its verdict that the passage is not reachable, which is a
      // different miss from a shell that never installed the layer (that one falls through).
      if (this.onLocate(annotation)) return;
      new Notice(
        annotation.drifted === true ? '原文已变动，编辑器里找不到这段。' : '在编辑器里找不到这段原文。',
      );
      return;
    }
    const view = this.editorViewFor(annotation.note_path);
    if (view !== null) {
      moveEditorTo(view, target);
      return;
    }
    // A drifted remark only ever asked for a scroll to its section, so an editor showing another
    // note is a miss worth naming; a live one was simply never placed anywhere.
    new Notice(
      annotation.drifted === true
        ? '原文已变动，编辑器里找不到这一节。'
        : '请先在编辑器里打开这篇笔记。',
    );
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
      this.fail('批注迁移失败', error);
      return;
    }
    // The note's own path changed, so a tab following the active note must reload.
    await this.refresh();
  }

  /**
   * Store one remark on this note and reload the list; a failure is shown, never swallowed.
   *
   * Returns the created annotation so the panel can make the create undoable.
   */
  async create(body: {
    scope: 'page' | 'selection';
    tag: AnnotationTag;
    comment?: string;
    anchor?: AnnotationAnchor | null;
  }): Promise<AnnotationView | null> {
    if (this.notePath === null) {
      new Notice('没有打开的笔记。');
      return null;
    }
    if (this.busy) return null;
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
      const created = await createAnnotation(settings.serverUrl, settings.token, input);
      await this.refresh();
      return toAnnotationView(created);
    } catch (error) {
      this.fail('保存失败', error);
      return null;
    } finally {
      this.busy = false;
    }
  }

  /** `标为已解决` / `重新打开`: flip the status through `PATCH`, then reload. */
  async toggleStatus(annotation: AnnotationView): Promise<void> {
    await this.mutate(
      (settings) =>
        updateAnnotation(settings.serverUrl, settings.token, annotation.id, {
          path: annotation.note_path,
          status: annotation.status === 'resolved' ? 'open' : 'resolved',
        }),
      '状态更新失败',
    );
  }

  /** `编辑`: rewrite the words and/or the intent of one remark. */
  async edit(annotation: AnnotationView, edit: AnnotationEdit): Promise<void> {
    await this.mutate(
      (settings) =>
        updateAnnotation(settings.serverUrl, settings.token, annotation.id, {
          path: annotation.note_path,
          comment: edit.comment,
          tag: edit.tag,
        }),
      '编辑失败',
    );
  }

  /** `删除`: drop one remark; the note's file goes with its last one, by the server's own rule. */
  async remove(annotation: AnnotationView): Promise<void> {
    await this.mutate(
      (settings) =>
        deleteAnnotation(settings.serverUrl, settings.token, annotation.id, annotation.note_path),
      '删除失败',
    );
  }

  /** `清理已解决`: prune every settled remark on the note in front. */
  async clearResolvedHere(): Promise<void> {
    if (this.notePath === null) {
      new Notice('没有打开的笔记。');
      return;
    }
    const note = this.notePath;
    await this.mutate(
      async (settings) => {
        const answer = await clearResolved(settings.serverUrl, settings.token, note);
        new Notice(`清理了 ${answer.removed} 条已解决批注。`);
        return answer;
      },
      '清理失败',
    );
  }

  /**
   * `复制`: fetch the canonical export for the note in front and put it on the clipboard.
   *
   * The text comes from the server, so this shell never assembles a second template of the same
   * instructions. It always exports the *open* remarks — copying a settled list to hand to an
   * external AI would ask it to redo work that is already done.
   */
  async copyExport(): Promise<void> {
    if (this.notePath === null) {
      new Notice('没有打开的笔记。');
      return;
    }
    const settings = this.getSettings();
    try {
      const payload = await exportAnnotations(settings.serverUrl, settings.token, {
        path: this.notePath,
        status: 'open',
      });
      await copyText(payload.markdown);
      new Notice(`已复制 ${payload.count} 条未解决批注。`);
    } catch (error) {
      this.fail('复制失败', error);
    }
  }

  /**
   * `↩ 撤销`: replay one recorded panel step backwards, through the same transport the forward
   * action used. Nothing here creates a Git commit, which is why the stack can exist at all.
   *
   * The panel has already popped the step, so a failure only reports itself — it never leaves the
   * stack claiming a state the disk does not have.
   */
  async undo(step: AnnotationUndoStep): Promise<void> {
    const settings = this.getSettings();
    try {
      switch (step.kind) {
        case 'create':
          await deleteAnnotation(
            settings.serverUrl,
            settings.token,
            step.annotation.id,
            step.annotation.note_path,
          );
          break;
        case 'delete':
          await this.recreate(settings, step.annotation);
          break;
        case 'update':
          await updateAnnotation(settings.serverUrl, settings.token, step.before.id, {
            path: step.before.note_path,
            comment: step.before.comment,
            tag: step.before.tag,
            status: step.before.status,
          });
          break;
      }
      await this.refresh();
    } catch (error) {
      this.fail('撤销失败', error);
    }
  }

  /** Put a deleted remark back: its content as it was, under a fresh id (ids are not content). */
  private async recreate(
    settings: ArkSettings,
    annotation: AnnotationView,
  ): Promise<void> {
    await createAnnotation(settings.serverUrl, settings.token, {
      path: annotation.note_path,
      scope: annotation.scope,
      tag: annotation.tag,
      anchor: toAnchorInput(annotation.anchor),
      comment: annotation.comment,
    });
  }

  /** One mutating call with the shared busy/progress/error handling and a reload after it. */
  private async mutate(
    run: (settings: ArkSettings) => Promise<unknown>,
    label: string,
  ): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    this.problem = '';
    try {
      await run(this.getSettings());
      await this.refresh();
    } catch (error) {
      this.fail(label, error);
    } finally {
      this.busy = false;
    }
  }

  private fail(label: string, error: unknown): void {
    const message = error instanceof Error ? error.message : String(error);
    this.problem = `${label}：${message}`;
    new Notice(this.problem);
    this.render();
  }

  private render(): void {
    const root = this.host;
    if (root === null) return;
    root.addClass('ark-annotations-view');
    // The panel owns hook state — its undo stack above all — so its mount node survives every
    // rebuild. Everything else here is chrome this view throws away and redraws.
    const panel = annotationsPanelMount(root);
    for (const child of [...root.children]) if (child !== panel) child.remove();

    const message = this.problem !== ''
      ? this.problem
      : this.notePath === null && this.scope === 'page'
        ? '还没有打开的笔记。'
        : null;
    if (message !== null) {
      panel.remove();
      const para = root.createEl('p', { text: message });
      para.addClass(this.problem !== '' ? 'mod-warning' : 'ark-annotations-idle');
      return;
    }
    if (panel.parentElement !== root) root.appendChild(panel);

    renderAnnotationsPanel(panel, {
      annotations: this.annotations,
      scope: this.scope,
      highlightedId: this.highlightId,
      activeNotePath: this.notePath,
      statusFilter: this.statusFilter,
      openCounts: this.openCounts,
      resolvedCount: this.resolvedCount(),
      onAddPage: () => this.addPageAnnotation(),
      onScopeChange: (scope) => void this.setScope(scope),
      onStatusFilterChange: (status) => void this.setStatusFilter(status),
      onToggleStatus: (annotation) => void this.toggleStatus(annotation),
      onEdit: (annotation, edit) => void this.edit(annotation, edit),
      onDelete: (annotation) => void this.remove(annotation),
      onCopy: () => void this.copyExport(),
      onClearResolved: () => void this.clearResolvedHere(),
      onUndo: (step) => void this.undo(step),
      onEmptyAction: () => this.addPageAnnotation(),
      onLocate: (annotation) => this.locate(annotation),
      ...(this.onRevise === null
        ? {}
        : {
            onReviseAll: () => this.reviseAll(),
            onReviseOne: (annotation) => this.reviseOne(annotation),
          }),
    });
  }

  /** How many settled remarks a `清理已解决` would prune right now. */
  private resolvedCount(): number {
    return this.annotations.filter((annotation) => annotation.status === 'resolved').length;
  }

  /**
   * `一键交给 Agent 改稿`: every open remark on this note, in one revision turn.
   *
   * The list it sends is the one on screen, filtered to `open` — a resolved remark has already
   * been dealt with, and re-sending it would ask the Agent to redo finished work. When the tab is
   * showing another note (or the `全部笔记` scope) the request still targets `this.notePath`, which
   * is what the badge and the editor underlines follow.
   */
  reviseAll(): void {
    if (this.onRevise === null || this.notePath === null) return;
    const open = this.annotations.filter(
      (annotation) => annotation.note_path === this.notePath && annotation.status === 'open',
    );
    if (open.length === 0) {
      new Notice('这篇笔记没有未解决的批注。');
      return;
    }
    this.onRevise({
      notePath: this.notePath,
      annotations: open,
      prompt: revisePrompt(this.notePath, open, false),
      single: false,
    });
  }

  /** `单条让 Agent 改`: one remark, and only that one. */
  reviseOne(annotation: AnnotationView): void {
    if (this.onRevise === null) return;
    this.onRevise({
      notePath: annotation.note_path,
      annotations: [annotation],
      prompt: revisePrompt(annotation.note_path, [annotation], true),
      single: true,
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
