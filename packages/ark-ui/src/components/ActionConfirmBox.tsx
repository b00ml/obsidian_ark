/**
 * ActionConfirmBox — one paused external action, and the two buttons that decide it.
 *
 * Host-agnostic: the host styles the `ark-pending-action-*` classes (Obsidian already does; the
 * standalone shell copies that stylesheet). Every value below came off a wire, so nothing may be
 * assumed about `arguments` — rendering has to survive `undefined`, objects, arrays, cyclic
 * structures and oversized strings without ever costing the card its buttons. A paused action a
 * person cannot answer is worse than ugly arguments.
 */

import { useRef } from 'preact/hooks';

/** What the buttons say. Exported so a host test asserts the words, not a selector. */
export const ACTION_CONFIRM_APPROVE_LABEL = '批准';
export const ACTION_CONFIRM_REJECT_LABEL = '拒绝';
export const ACTION_CONFIRM_REASON_PLACEHOLDER = '附言（可选）：拒绝时说明理由，批准时补充说明';

export type ActionConfirmState = 'pending' | 'approved' | 'rejected' | 'expired';

export interface ActionConfirmAction {
  action_id: string;
  tool: string;
  /**
   * The call's arguments, exactly as the wire sent them: usually a JSON object, sometimes a
   * string, occasionally junk. Typed `unknown` so every reader renders it deliberately.
   */
  arguments?: unknown;
  /** What the call will do, in one sentence, when the server sent one. */
  summary?: string;
  /** Defaults to `pending` — an action without an explicit state still needs an answer. */
  state?: ActionConfirmState;
}

export interface ActionConfirmBoxProps {
  action: ActionConfirmAction;
  onApprove: (actionId: string, reason?: string) => void;
  onReject: (actionId: string, reason?: string) => void;
}

/**
 * The arguments of a pending action, as text ready for a `<pre>`.
 *
 * A pending action arrives with its arguments as a JSON object (`ark.pending_action` sends the
 * same shape `ark.tool_call` does), while other readers get a string — and a broken frame may
 * carry a JSON string or plain junk text. One normalizer keeps that whole difference in one
 * place; an unserialisable value degrades to empty text instead of an exception.
 */
export function actionArgumentsText(value: unknown, indent = 2): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') {
    const text = value.trim();
    return text === '{}' ? '' : text;
  }
  try {
    const rendered = JSON.stringify(value, null, indent);
    return rendered === undefined || rendered === '{}' ? '' : rendered;
  } catch {
    return ''; // a cyclic or otherwise unserialisable value must not cost the reader the card
  }
}

/**
 * The note the user typed, or nothing: a blank input means "no note", so a decision made without
 * one travels as exactly the request it always was.
 */
function reasonOf(input: HTMLTextAreaElement | null): string | undefined {
  const value = input?.value.trim() ?? '';
  return value === '' ? undefined : value;
}

export function ActionConfirmBox({ action, onApprove, onReject }: ActionConfirmBoxProps) {
  const reasonRef = useRef<HTMLTextAreaElement | null>(null);
  const state: ActionConfirmState = action.state ?? 'pending';
  const pending = state === 'pending';

  // The sentence the server composed is what the reader decides on; the tool id is the footnote.
  const summary = typeof action.summary === 'string' ? action.summary.trim() : '';
  const title = summary !== '' ? summary : `确认：${action.tool}`;

  const args = actionArgumentsText(action.arguments);

  const decide = (decision: 'approve' | 'reject') => (): void => {
    const reason = reasonOf(reasonRef.current);
    if (decision === 'approve') onApprove(action.action_id, reason);
    else onReject(action.action_id, reason);
  };

  return (
    <div class={`ark-pending-action ark-pending-action-${state}`}>
      <div class="ark-pending-action-title">{title}</div>
      <div class="ark-pending-action-tool">{action.tool}</div>

      {args !== '' && (
        <details class="ark-pending-action-details">
          <summary>查看参数</summary>
          <pre class="ark-pending-action-args">{args}</pre>
        </details>
      )}

      {pending ? (
        <>
          {/* One optional note for either decision: on a reject it becomes the reason the model
              reads, on an approve it is appended to the tool's receipt. Read at click time, not
              per keystroke, so the card stays stateless about it. */}
          <textarea
            ref={reasonRef}
            class="ark-pending-action-reason"
            rows={2}
            placeholder={ACTION_CONFIRM_REASON_PLACEHOLDER}
            aria-label="附言（可选）"
          />
          <div class="ark-pending-action-buttons">
            {/* `ark-pending-action-approve` is the host-styling hook: Obsidian's own
                `button:not(.clickable-icon)` rule clobbers `mod-cta`, so the primary action
                restates its emphasis as `button.ark-pending-action-approve` (DESIGN.md §4). */}
            <button type="button" class="mod-cta ark-pending-action-approve" onClick={decide('approve')}>
              {ACTION_CONFIRM_APPROVE_LABEL}
            </button>
            <button type="button" onClick={decide('reject')}>
              {ACTION_CONFIRM_REJECT_LABEL}
            </button>
          </div>
        </>
      ) : (
        <div class="ark-pending-action-status">{state}</div>
      )}
    </div>
  );
}
