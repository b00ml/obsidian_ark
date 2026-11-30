/**
 * 选区轻浮条: the one-row bar that appears next to a passage selected in Live Preview.
 *
 * Four things happen here, and each is a decision about what *not* to do:
 *
 *  - **The editor keeps the focus.** `mousedown` on the bar is cancelled (the comment box
 *    excepted), so pressing a control never moves the caret or collapses the editor's selection:
 *    `Ctrl/Cmd+C` still copies the passage after the bar appeared. That copy is the regression
 *    this surface can most easily cause, and the reason the bar only renders.
 *  - **Nothing is created until an action runs.** `Esc`, an outside click, a note switch or a
 *    new selection all just tear the bar down — no annotation, no request.
 *  - **The popover hangs off `document.body`.** `position: fixed` under the editor's container
 *    would be positioned against a transformed ancestor and clipped (docs/testing.md jsdom
 *    blind spot 2), so the bar is a child of the body, placed from `getBoundingClientRect()`
 *    viewport coordinates.
 *  - **`删减` needs no typing.** It stores a `delete` remark with a blank comment; the server
 *    turns that into its canonical instruction (`ark_core.annotations.DELETE_DEFAULT_COMMENT`),
 *    so the rule stays in one place instead of being restated here.
 *
 * The capture (`selection.ts`), the annotation client (`annotationsClient.ts`) and the rewrite
 * adapter (`inlineRewrite.ts`) all already exist; this file is the bar, the picker and the
 * wiring between them.
 */

import { Notice, type Editor, type EditorPosition } from 'obsidian';
import {
  ANNOTATION_TAG_LABELS,
  InlineRewriteDialog,
  h,
  render,
  type AnnotationTag,
  type InlineRewriteAsk,
} from '../../ark-ui/src/index';
import { createAnnotation, type AnnotationAnchor } from './annotationsClient';
import { requestInlineRewrite } from './inlineRewrite';
import type { ArkSettings } from './settings';
import { anchorOf, attachmentSnippet, insertBelowText, type SelectionContext } from './selection';
import type { ChatAttachment } from './chatClient';
export { captureSelection, type SelectionContext } from './selection';

/** The four actions, in the order the bar renders them. */
export const SELECTION_ACTIONS = ['attach', 'rewrite', 'annotate', 'delete'] as const;
export type SelectionAction = (typeof SELECTION_ACTIONS)[number];

/** The labels the bar shows; exported so a test reads the same vocabulary the bar draws. */
export const SELECTION_ACTION_LABELS: Record<SelectionAction, string> = {
  attach: '添加到对话',
  rewrite: '快捷润色',
  annotate: '加批注',
  delete: '删减',
};

/** Where the bar sits above the selection (spec: 8px above it). */
export const BAR_OFFSET_PX = 8;
/** Keeps the bar off the window edges. */
const EDGE_MARGIN_PX = 8;

/**
 * The rectangle a popover is placed against.
 *
 * Deliberately not a `DOMRect`: jsdom has no layout, so every element measures zero there, and
 * the callers that matter (the editor's DOM selection, the keyboard) compute these four numbers
 * themselves. A real browser hands a `DOMRect` from `getBoundingClientRect()` straight in.
 */
export interface SelectionRect {
  left: number;
  top: number;
  bottom: number;
  width: number;
}

/**
 * One resolved selection: the passage, its note, and the editor when there is one.
 *
 * `editor` is null in Reading View, which has no editor to read positions from or to write
 * through. That is why the two write-through-the-editor actions (rewrite, attach-to-note) are
 * offered only where an editor exists, while the two annotation actions work in both modes.
 */
export interface ResolvedSelection {
  path: string;
  context: SelectionContext;
  editor: Editor | null;
}

/** What the bar needs from the shell. Every entry is a callback: the bar knows no view. */
export interface SelectionBarDeps {
  /**
   * Capture the selection as it is *now*, in whichever mode the workspace is in. Null when
   * nothing is selected or the passage cannot be located in the note.
   */
  resolve(): Promise<ResolvedSelection | null>;
  /** Hand the passage to the chat composer as a removable attachment chip. */
  attach(item: ChatAttachment): void;
  /** A remark was stored: bump the tally the tab badge and the next request share, and reload. */
  stored(path: string): void;
  /** The note in front *now*; a rewrite that outlived its note must not be written into another. */
  activePath(): string | null;
  settings(): ArkSettings;
}

/** Where a fixed-position popover goes for a selection rectangle. */
function placeAbove(rect: SelectionRect, width: number, height: number): { left: number; top: number } {
  const maxLeft = Math.max(EDGE_MARGIN_PX, window.innerWidth - width - EDGE_MARGIN_PX);
  const left = Math.min(Math.max(EDGE_MARGIN_PX, rect.left), maxLeft);
  const above = rect.top - BAR_OFFSET_PX - height;
  if (above >= EDGE_MARGIN_PX) return { left, top: above };
  // No room above (a passage on the first visible line): drop below rather than off-screen.
  const maxTop = Math.max(EDGE_MARGIN_PX, window.innerHeight - height - EDGE_MARGIN_PX);
  return { left, top: Math.min(rect.bottom + BAR_OFFSET_PX, maxTop) };
}

/** The note's file name, for an attachment title when the passage has no heading above it. */
function basename(path: string): string {
  const at = path.lastIndexOf('/');
  return at < 0 ? path : path.slice(at + 1);
}

/**
 * The bar itself: one row of four buttons, a tag picker, a comment box, and the rewrite dialog
 * it opens. One instance per plugin, so a session's listeners and popovers cannot accumulate.
 */
export class SelectionBar {
  private el: HTMLElement | null = null;
  /** Which note the open bar belongs to, so a note switch can drop it. */
  private openPath: string | null = null;
  /** The selection's rectangle, kept so a taller state re-places against it. */
  private anchorRect: SelectionRect | null = null;
  /** The rewrite dialog mounted on the body, if any. */
  private dialog: HTMLElement | null = null;
  /** A store can outlive the bar; a late answer must not touch whatever replaced it. */
  private generation = 0;

  constructor(private readonly deps: SelectionBarDeps) {}

  /**
   * Show the bar over `rect` for the selection in `path`, and optionally run one action at
   * once — that is how the right-click menu and `Mod+Shift+M` reach the same surface without a
   * mouse position: they compute the rectangle themselves.
   */
  beginAt(rect: SelectionRect, path: string, action?: SelectionAction): void {
    this.show(rect, path);
    if (action !== undefined) void this.run(action, path);
  }

  /** Show the bar over `rect` (viewport coordinates) for the selection in `path`. */
  show(rect: SelectionRect, path: string): void {
    this.hide();
    this.generation += 1;
    const bar = document.createElement('div');
    bar.className = 'ark-selection-bar';
    bar.setAttribute('role', 'toolbar');
    bar.setAttribute('aria-label', '选区操作');
    // Keep the editor's focus and its selection: `click` still fires after a cancelled mousedown.
    bar.addEventListener('mousedown', (event) => {
      // The comment box is the one control the writer has to be able to type into.
      if ((event.target as HTMLElement | null)?.tagName === 'TEXTAREA') return;
      event.preventDefault();
    });
    for (const action of SELECTION_ACTIONS) {
      const button = this.button(action, SELECTION_ACTION_LABELS[action], 'ark-selection-action');
      button.addEventListener('click', () => void this.run(action, path));
      bar.appendChild(button);
    }
    document.body.appendChild(bar);
    this.el = bar;
    this.openPath = path;
    this.anchorRect = rect;
    this.place();
  }

  /** Is a bar showing for `path`? A bar left over from another note is not. */
  isOpenFor(path: string | null): boolean {
    return this.el !== null && this.openPath === path;
  }

  /** Tear the bar down. Creates nothing: this is what `Esc`, an outside click and a note switch do. */
  hide(): void {
    this.el?.remove();
    this.el = null;
    this.openPath = null;
    this.anchorRect = null;
    // A dismissed bar dismisses its dialog with it: neither may outlive the selection.
    if (this.dialog !== null) {
      render(null, this.dialog);
      this.dialog.remove();
      this.dialog = null;
    }
  }

  /** Drop everything (plugin unload, or the automatic bar switched off). */
  dispose(): void {
    this.hide();
  }

  /** True while the rewrite dialog is up; a second bar then has nothing to act on. */
  get dialogOpen(): boolean {
    return this.dialog !== null;
  }

  // ------------------------------------------------------------------ placement

  private place(): void {
    const el = this.el;
    const rect = this.anchorRect;
    if (el === null || rect === null) return;
    const box = el.getBoundingClientRect();
    // jsdom reports zero for everything; the bar's own style carries the size it will have.
    const width = box.width || 240;
    const height = box.height || 32;
    const { left, top } = placeAbove(rect, width, height);
    el.style.left = `${Math.round(left)}px`;
    el.style.top = `${Math.round(top)}px`;
  }

  private button(action: string, label: string, className: string): HTMLButtonElement {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = className;
    button.textContent = label;
    button.dataset.action = action;
    return button;
  }

  // ------------------------------------------------------------------ the four actions

  /**
   * One action, against the selection as it is *now*.
   *
   * Re-captured rather than reused from when the bar was drawn: the writer may have moved the
   * caret in the meantime, and acting on a stale range would store an anchor or edit bytes they
   * are no longer pointing at. When it is gone, say so instead of guessing.
   */
  private async run(action: SelectionAction, path: string): Promise<void> {
    const resolved = await this.deps.resolve();
    if (resolved === null || resolved.path !== path) {
      this.hide();
      return;
    }
    switch (action) {
      case 'attach':
        this.attach(resolved.context);
        return;
      case 'delete':
        await this.store(resolved, 'delete', '');
        return;
      case 'annotate':
        this.pickTag(resolved);
        return;
      case 'rewrite':
        if (resolved.editor === null) {
          this.hide();
          new Notice('快捷润色需要在编辑区里划选（阅读模式只能记批注）。');
          return;
        }
        this.openRewrite(resolved, resolved.editor);
        return;
    }
  }

  /** `添加到对话`: snapshot the passage into a composer chip, then close without a request. */
  private attach(context: SelectionContext): void {
    this.deps.attach({
      kind: 'selection',
      path: context.path,
      title: context.heading ?? basename(context.path),
      snippet: attachmentSnippet(context.text),
    });
    this.hide();
  }

  /** Store one `selection` remark; a blank comment is only legal for `delete`. */
  private async store(resolved: ResolvedSelection, tag: AnnotationTag, comment: string): Promise<void> {
    const generation = this.generation;
    const settings = this.deps.settings();
    this.hide();
    try {
      await createAnnotation(settings.serverUrl, settings.token, {
        path: resolved.path,
        scope: 'selection',
        tag,
        anchor: anchorOf(resolved.context) as AnnotationAnchor,
        ...(comment.trim() !== '' ? { comment } : {}),
      });
      this.deps.stored(resolved.path);
    } catch (error) {
      if (generation !== this.generation) return;
      new Notice(`保存批注失败：${error instanceof Error ? error.message : String(error)}`);
    }
  }

  /**
   * `加批注`: the five intents and the comment box on one screen.
   *
   * One step, not two. The old flow asked for a tag first and only then revealed the box, so a
   * writer who changed their mind had to cancel back out and start over — and the box appeared
   * just as they had begun typing a tag-driven sentence. Now the choice highlights (`aria-pressed`)
   * and the box is always there: switching tags keeps whatever was already typed, and `删减`
   * stays save-with-nothing-typed.
   */
  private pickTag(resolved: ResolvedSelection): void {
    const bar = this.el;
    if (bar === null) return;
    bar.replaceChildren();

    // The chosen tag lives on the bar, not in a closure the tag buttons each capture: every
    // button has to see the *current* choice, and the save handler reads it at click time.
    let chosen: AnnotationTag = 'rewrite';

    const row = document.createElement('div');
    row.className = 'ark-selection-tags';
    row.setAttribute('role', 'group');
    row.setAttribute('aria-label', '批注意图');

    const input = document.createElement('textarea');
    input.className = 'ark-selection-comment';
    input.rows = 2;
    input.setAttribute('aria-label', '批注内容');

    const placeholderFor = (tag: AnnotationTag): string =>
      tag === 'delete' ? '可不填：留空即存「删除选中片段」' : `${ANNOTATION_TAG_LABELS[tag]}：写一句批注`;

    const save = this.button('save', '保存', 'ark-selection-save');

    const syncChoice = (): void => {
      row.querySelectorAll<HTMLButtonElement>('button[data-tag]').forEach((button) => {
        button.setAttribute('aria-pressed', button.dataset.tag === chosen ? 'true' : 'false');
      });
      input.placeholder = placeholderFor(chosen);
      // `删减` is the one intent that may be stored with nothing typed, so it is the only one
      // whose save button is always live.
      save.disabled = chosen !== 'delete' && input.value.trim() === '';
    };

    for (const tag of Object.keys(ANNOTATION_TAG_LABELS) as AnnotationTag[]) {
      const button = this.button(tag, ANNOTATION_TAG_LABELS[tag], 'ark-selection-tag');
      button.dataset.tag = tag;
      button.addEventListener('click', () => {
        chosen = tag;
        syncChoice();
        input.focus();
      });
      row.appendChild(button);
    }

    const cancel = this.button('cancel', '取消', 'ark-selection-cancel');
    cancel.addEventListener('click', () => this.hide());
    row.appendChild(cancel);

    input.addEventListener('input', syncChoice);
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        // A cancel here, not a keystroke for the document listener to also act on.
        event.preventDefault();
        event.stopPropagation();
        this.hide();
        return;
      }
      if (event.key !== 'Enter' || event.shiftKey) return;
      event.preventDefault();
      void this.store(resolved, chosen, input.value);
    });
    save.addEventListener('click', () => void this.store(resolved, chosen, input.value));

    bar.appendChild(row);
    bar.appendChild(input);
    bar.appendChild(save);
    syncChoice();
    this.place();
    input.focus();
  }

  /**
   * `快捷润色`: the shared dialog, pre-filled with the passage and its surrounding prose.
   *
   * Both apply paths write through `editor.replaceRange`, so the edit lands in Obsidian's own
   * undo stack and manufactures no Git commit (ADR 0005: host edits are not Ark operations).
   */
  private openRewrite(resolved: ResolvedSelection, editor: Editor): void {
    const context = resolved.context;
    this.hide();
    const settings = this.deps.settings();
    const mount = document.createElement('div');
    mount.className = 'ark-selection-dialog';
    document.body.appendChild(mount);
    this.dialog = mount;

    const close = (): void => {
      if (this.dialog !== mount) return;
      render(null, mount);
      mount.remove();
      this.dialog = null;
    };
    const applyAt = (text: string, from: EditorPosition, to?: EditorPosition): void => {
      // The note may have been switched while the model was answering; writing then would edit
      // a document the writer is no longer looking at.
      if (this.deps.activePath() !== context.path) {
        close();
        new Notice('笔记已经切换，改写结果没有写入。');
        return;
      }
      editor.replaceRange(text, from, to);
      close();
    };

    render(
      h(InlineRewriteDialog, {
        text: context.text,
        request: (ask: InlineRewriteAsk) => requestInlineRewrite(settings.serverUrl, settings.token, ask),
        onReplace: (rewritten: string) => applyAt(rewritten, context.range.from, context.range.to),
        // 在下方插入: keep the passage, add the suggestion below the paragraph it sits in.
        onInsertBelow: (rewritten: string) => applyAt(insertBelowText(rewritten), context.insertAt),
        onCancel: close,
        contextBefore: context.contextBefore,
        contextAfter: context.contextAfter,
        notePath: context.path,
      }),
      mount,
    );
  }
}
