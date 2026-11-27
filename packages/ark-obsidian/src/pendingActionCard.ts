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

export interface PendingActionHandlers {
  approve: (actionId: string) => void;
  reject: (actionId: string) => void;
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
    const buttons = div(doc, 'ark-pending-action-buttons');
    const approve = button(doc, APPROVE_LABEL, 'mod-cta');
    approve.onclick = () => handlers.approve(action.action_id);
    const reject = button(doc, REJECT_LABEL);
    reject.onclick = () => handlers.reject(action.action_id);
    buttons.append(approve, reject);
    card.append(buttons);
  } else {
    card.append(div(doc, 'ark-pending-action-status', action.state));
  }

  container.append(card);
}