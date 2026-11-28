/**
 * The confirmation card: one pending tool call, and the two buttons that decide it.
 *
 * The card itself now lives in the shared primitive library (`ActionConfirmBox`, in `ark-ui`), so
 * the Obsidian panel and the future standalone shell answer a paused action with exactly the same
 * component. This module is the thin adapter the host keeps: the entry signature, the labels and
 * the handler shape the panel (and the tests) already use, delegated to the primitive.
 *
 * Plain DOM, not Obsidian's `createDiv`/`createEl` helpers: those exist only inside the app, so a
 * card built on them can never be tested outside it.
 */

import {
  ACTION_CONFIRM_APPROVE_LABEL,
  ACTION_CONFIRM_REASON_PLACEHOLDER,
  ACTION_CONFIRM_REJECT_LABEL,
  ActionConfirmBox,
  h,
  render,
  type ActionConfirmAction,
} from '../../ark-ui/src/index';
import type { PendingAction } from './chatModel';

/** What the buttons say. Exported so a test asserts the words, not a selector. */
export const APPROVE_LABEL = ACTION_CONFIRM_APPROVE_LABEL;
export const REJECT_LABEL = ACTION_CONFIRM_REJECT_LABEL;
export const REASON_PLACEHOLDER = ACTION_CONFIRM_REASON_PLACEHOLDER;

export interface PendingActionHandlers {
  approve: (actionId: string, reason?: string) => void;
  reject: (actionId: string, reason?: string) => void;
}

/** The attribute marking the one element the primitive is mounted into, per container. */
const ROOT_ATTRIBUTE = 'data-ark-confirm-root';

/**
 * Draw one pending action into `container`.
 *
 * The primitive mounts into a fresh child of `container` — never into the container itself,
 * which in the live panel already holds the transcript and must not be diffed by Preact. The
 * entry may be called again for the same container (a decision that turns the card into its
 * settled state, a second `ark.pending_action`), so a previous mount is dropped first.
 */
export function renderPendingAction(
  container: HTMLElement,
  action: PendingAction,
  handlers: PendingActionHandlers,
): void {
  const doc = container.ownerDocument;
  for (const child of Array.from(container.children)) {
    if (child.hasAttribute(ROOT_ATTRIBUTE)) child.remove();
  }

  const root = doc.createElement('div');
  root.setAttribute(ROOT_ATTRIBUTE, '');
  container.appendChild(root);

  // Preact 10 resolves host nodes against the ambient `document`. Pin it to the container's own
  // document for the duration of the mount: a no-op inside Obsidian (same document) and the one
  // thing that lets a test render the card into its own jsdom without globals.
  const globals = globalThis as { document?: Document };
  const previous = globals.document;
  globals.document = doc;
  try {
    render(
      h(ActionConfirmBox, {
        action: action as ActionConfirmAction,
        onApprove: handlers.approve,
        onReject: handlers.reject,
      }),
      root,
    );
  } finally {
    globals.document = previous;
  }
}
