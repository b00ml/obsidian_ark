/**
 * The workbench focus that rides one chat request as `ark.workbench`.
 *
 * The Obsidian reading (`workspace.getActiveFile()`, `editor.getVisibleRange()`,
 * `editor.getSelection()`) happens in the view shell (`ChatView`); this module is the pure
 * collector so the request construction is testable without the obsidian package. The focus
 * is burn-after-send: it is rebuilt from scratch for every message, so a later send carries
 * only the focus the user is looking at now — never the previous round's note or selection.
 */

import type { ChatAttachment, WorkbenchActiveNote, WorkbenchFocus } from './chatClient';

/** The Obsidian pieces the collector needs, extracted by the shell. */
export interface WorkbenchDeps {
  /** The note in front of the user (`workspace.getActiveFile()`), or null when none. */
  readonly activePath: string | null;
  /** The editor's visible line range (`editor.getVisibleRange()`), or null without an editor. */
  readonly visibleRange: [number, number] | null;
  /** The editor's selected text (`editor.getSelection()`), or null when there is none. */
  readonly selection: string | null;
  /**
   * How many remarks still wait on `activePath`, from the shell's annotation cache. Omitted
   * when the shell has no tally for the note at all — an unknown count is not `0`, and
   * `- 未解决批注：0 条` in the prompt would tell the agent the review is finished.
   */
  readonly openAnnotationsCount?: number;
}

/**
 * The focus for this one send, or undefined when there is nothing to say: no note open and
 * no attachments.
 *
 * `open_annotations_count` rides along only when it is a real, non-negative integer: the
 * agent admits it (`ark_agent.projection.sanitize_workbench`) and renders it as one line of
 * the ephemeral workbench block, which is what makes the private `annotations` toolset
 * pre-mount for a note that still has review remarks on it. It is deliberately *not*
 * persisted anywhere — it is rebuilt from the live cache at every send.
 */
export function collectWorkbenchFocus(
  deps: WorkbenchDeps,
  attachments: ChatAttachment[]
): WorkbenchFocus | undefined {
  if (!deps.activePath && attachments.length === 0) return undefined;

  const focus: WorkbenchFocus = {};
  if (deps.activePath) {
    const note: WorkbenchActiveNote = { path: deps.activePath };
    if (deps.visibleRange) note.visible_range = deps.visibleRange;
    if (deps.selection) note.selection = deps.selection;
    const count = deps.openAnnotationsCount;
    if (typeof count === 'number' && Number.isInteger(count) && count >= 0) {
      note.open_annotations_count = count;
    }
    focus.active_note = note;
  }
  if (attachments.length > 0) {
    focus.attachments = attachments.map((item) => ({ ...item }));
  }
  return focus;
}
