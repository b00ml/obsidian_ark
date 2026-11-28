/**
 * The confirmation card: one pending tool call, and the two buttons that decide it.
 *
 * Kept out of `chatView` so it can be rendered and asserted without an Obsidian workspace. The
 * card is the only place a person can answer a paused action, and it had no test at all - which
 * is how a bad `arguments` shape took its buttons away without anything failing.
 *
 * Plain DOM, not Obsidian's `createDiv`/`createEl` helpers: those exist only inside the app, so a
 * card built on them can never be tested outside it.
 */

import type { PendingAction } from './chatModel';
import { actionArgumentsText } from './traceText';

/** What the buttons say. Exported so a test asserts the words, not a selector. */
export const APPROVE_LABEL = '批准';
export const REJECT_LABEL = '拒绝';
export const REASON_PLACEHOLDER = '附言（可选）：拒绝时说明理由，批准时补充说明';

export interface PendingActionHandlers {
  approve: (actionId: string, reason?: string) => void;
  reject: (actionId: string, reason?: string) => void;
}

function div(doc: Document, className: string, text?: string): HTMLElement {
  const el = doc.createElement('div');
  el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function button(doc: Document, label: string, className?: string): HTMLButtonElement {
  const el = doc.createElement('button');
  el.type = 'button';
  el.textContent = label;
  if (className !== undefined) el.className = className;
  return el;
}

/**
 * The note the user typed, or nothing: a blank input means "no note", so a decision made without
 * one travels as exactly the request it always was.
 */
function reasonOf(input: HTMLTextAreaElement | null): string | undefined {
  const value = input?.value.trim() ?? '';
  return value === '' ? undefined : value;
}

/**
 * Draw one pending action into `container`.
 *
 * Every value that reaches here came off a wire, so nothing may be assumed about it: rendering
 * the arguments has to survive `undefined`, an object, or a string, and must not throw before
 * the buttons exist.
 */
export function renderPendingAction(
  container: HTMLElement,
  action: PendingAction,
  handlers: PendingActionHandlers,
): void {
  const doc = container.ownerDocument;
  const card = div(doc, `ark-pending-action ark-pending-action-${action.state}`);

  // The sentence the server composed is what the reader decides on; the tool id is the footnote.
  const summary = action.summary?.trim();
  card.append(div(doc, 'ark-pending-action-title',
    summary !== undefined && summary !== '' ? summary : `确认：${action.tool}`));
  card.append(div(doc, 'ark-pending-action-tool', action.tool));

  const args = actionArgumentsText(action.arguments);
  if (args !== '') {
    const details = doc.createElement('details');
    details.className = 'ark-pending-action-details';
    const label = doc.createElement('summary');
    label.textContent = '查看参数';
    const pre = doc.createElement('pre');
    pre.className = 'ark-pending-action-args';
    pre.textContent = args;
    details.append(label, pre);
    card.append(details);
  }

  if (action.state === 'pending') {
    // One optional note for either decision: on a reject it becomes the reason the model reads,
    // on an approve it is appended to the tool's receipt. Reading it at click time (not per
    // keystroke) keeps the card stateless.
    const reason = doc.createElement('textarea');
    reason.className = 'ark-pending-action-reason';
    reason.rows = 2;
    reason.placeholder = REASON_PLACEHOLDER;
    reason.setAttribute('aria-label', '附言（可选）');
    card.append(reason);

    const buttons = div(doc, 'ark-pending-action-buttons');
    const approve = button(doc, APPROVE_LABEL, 'mod-cta');
    approve.onclick = () => handlers.approve(action.action_id, reasonOf(reason));
    const reject = button(doc, REJECT_LABEL);
    reject.onclick = () => handlers.reject(action.action_id, reasonOf(reason));
    buttons.append(approve, reject);
    card.append(buttons);
  } else {
    card.append(div(doc, 'ark-pending-action-status', action.state));
  }

  container.append(card);
}
