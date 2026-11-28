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
}

/**
 * The focus for this one send, or undefined when there is nothing to say: no note open and
 * no attachments. `open_annotations_count` is deliberately omitted — Ark has no annotation
 * system, and a field the host cannot fill must not ride the request.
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
    focus.active_note = note;
  }
  if (attachments.length > 0) {
    focus.attachments = attachments.map((item) => ({ ...item }));
  }
  return focus;
}
