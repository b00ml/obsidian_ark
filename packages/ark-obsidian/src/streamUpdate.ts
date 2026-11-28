/**
 * What a streamed event must do to the panel.
 *
 * The rule the chat view follows is: never rebuild the panel during a turn. Every event resolves to
 * the one small DOM change it needs, decided here (pure, testable) instead of inside `chatView`
 * (which needs Obsidian to run).
 *
 * Rebuilding per event is what made the view flash: it replayed the entry animation on every
 * message already on screen, threw away the composer's state and reset the scroll position.
 */

import type { SSEEvent } from './chatClient';
import type { ChatState } from './chatModel';

export type StreamAction =
  /** The event changed nothing that is on screen. */
  | { kind: 'skip' }
  /** Text for the bubble that is already streaming: append it, touch nothing else. */
  | { kind: 'append-delta'; delta: string }
  /** Text but no bubble to put it in yet: draw the assistant bubble, then append. */
  | { kind: 'create-bubble' }
  /** A tool card appeared. */
  | { kind: 'tool-call'; callId: string }
  /** A tool card finished; fill in its result. */
  | { kind: 'tool-result'; callId: string }
  /** A snapshot was recorded: the undo button may become available. */
  | { kind: 'snapshot' }
  /** Note references arrived: they go above the assistant bubble's body, not a rebuild. */
  | { kind: 'references' }
  /** The turn is waiting for the user to approve a write. */
  | { kind: 'pending-action' }
  /** A pre-first-delta model switch was recorded: the turn's trace gets one quiet notice. */
  | { kind: 'failover' }
  /** The turn failed. */
  | { kind: 'error' };

/**
 * Decide the single DOM change one SSE event needs.
 *
 * `changed` is whether `applyEvent` produced a new state at all — a session id, for example, is
 * tracked on the view and leaves the state object identical, so nothing on screen moves.
 * `hasLiveBubble` is whether the current turn's assistant bubble is on screen and can take text.
 */
export function planStreamAction(
  event: SSEEvent,
  changed: boolean,
  hasLiveBubble: boolean,
): StreamAction {
  if (!changed) return { kind: 'skip' };

  if ('delta' in event) {
    return hasLiveBubble
      ? { kind: 'append-delta', delta: event.delta }
      : { kind: 'create-bubble' };
  }

  switch (event.type) {
    case 'ark.tool_call':
      return { kind: 'tool-call', callId: event.call_id };
    case 'ark.tool_result':
      return { kind: 'tool-result', callId: event.call_id };
    case 'ark.snapshot':
      return { kind: 'snapshot' };
    case 'ark.references':
      return { kind: 'references' };
    case 'ark.pending_action':
      return { kind: 'pending-action' };
    case 'ark.failover':
      // Not `skip`: the switch happened before any body text, and the only place the user
      // ever sees it is the turn's trace — one muted line among the steps.
      return { kind: 'failover' };
    case 'ark.error':
      return { kind: 'error' };
    default:
      return { kind: 'skip' };
  }
}

/**
 * The assistant message a delta belongs to, or null when the turn has not started one.
 *
 * A delta continues the last message only when that message is an assistant one; otherwise it
 * opens a new assistant turn (the server sends text before any tool call).
 */
export function deltaTarget(state: ChatState): 'continue' | 'new' | 'none' {
  const last = state.messages[state.messages.length - 1];
  if (last === undefined) return 'none';
  return last.role === 'assistant' ? 'continue' : 'new';
}

/** Rebuilds a turn costs, whatever its token count. Used by the tests to state the guarantee. */
export function rebuildsFor(
  events: SSEEvent[],
  startWithLiveBubble = false,
): number {
  let hasLiveBubble = startWithLiveBubble;
  let rebuilds = 0;
  for (const event of events) {
    const action = planStreamAction(event, true, hasLiveBubble);
    if (action.kind === 'create-bubble') {
      rebuilds += 1;
      hasLiveBubble = true;
    }
  }
  return rebuilds;
}
