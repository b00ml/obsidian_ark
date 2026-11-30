/**
 * Chat state: messages, streaming, tool calls, confirmations, snapshots, errors.
 */

import {
  ERROR_CATEGORIES,
  type ArkErrorCategory,
  type ArkSnapshotEvent,
  type ChatMessage,
  type NoteReference,
  type PlanStep,
  type SSEEvent,
  type SessionRecord,
} from './chatClient';

export interface ToolResult {
  ok: boolean;
  result: string;
  /** How the call ended. `ok` alone cannot tell a proved failure from an unknown result. */
  state?: 'ok' | 'failed' | 'not_run' | 'indeterminate';
  /** How long the tool ran, when the server reports it. */
  durationMs?: number;
}

export interface ToolCall {
  call_id: string;
  tool: string;
  /**
   * The parsed arguments object the server sent (`ark.tool_call`), not a string. `unknown`
   * forces every reader to render deliberately; the restored-conversation builder keeps ''
   * for calls the session record never carried arguments for.
   */
  arguments: unknown;
  result?: ToolResult;
  expanded: boolean;
}

export interface PendingAction {
  action_id: string;
  tool: string;
  /**
   * The call's arguments, as the server sent them.
   *
   * The server sends a JSON object here (the same shape `ark.tool_call` carries), not a string.
   * The type says `unknown` so every reader has to render it deliberately instead of calling a
   * string method on it - doing the latter is what broke the card's buttons.
   */
  arguments: unknown;
  /** What the call will do, in one sentence, when the server sends it. */
  summary?: string;
  state: 'pending' | 'approved' | 'rejected' | 'expired';
}

/**
 * One pre-first-delta model switch (`ark.failover`), as the turn's trace notice reads it.
 *
 * The switch happens before any body text, so it is never an alert — the panel renders it
 * as one quiet line inside the turn's trace fold.
 */
export interface FailoverNotice {
  /** The model whose call failed before the first token reached the stream. */
  failedModel: string;
  /** The candidate that took over; null when no candidate remained. */
  nextModel?: string | null;
  /** Why the failed candidate was skipped (`ark.failover.category`). */
  category: string;
  /** The redacted failure detail. */
  detail: string;
  /** The UTC instant of the switch, when the payload carried one. */
  at?: string;
}

export interface AssistantMessage {
  role: 'assistant';
  content: string;
  toolCalls: ToolCall[];
  /** Notes this turn's read-only tools touched; the panel renders one chip per path. */
  references?: NoteReference[];
  /**
   * The pre-first-delta model switches this turn recorded (`ark.failover`), in arrival
   * order; the panel renders one quiet trace line each.
   */
  failovers?: FailoverNotice[];
  /**
   * The server turn this reply belongs to, announced on the SSE stream (`ark.session`,
   * and again on the terminal events). A rating on the bubble posts against it.
   */
  turnId?: string;
  /**
   * What this turn cost, frozen when it finished. The panel's live counters are reset by
   * `finishTurn()`, so without a copy on the message a full repaint (tab switch, session open,
   * new conversation) lost the "5 步 · 5 次工具 · 1m08s" line the user had been reading.
   */
  turnCost?: TurnCost;
}

/** One finished turn's cost line, persisted on its assistant message. */
export interface TurnCost {
  steps: number;
  toolCalls: number;
  durationMs: number;
  inputTokens: number;
  outputTokens: number;
  /** The snapshot to inspect/undo, when the turn committed one. */
  snapshot?: { commit: string; files: number } | null;
}

export interface UndoResult {
  commit: string;
  files: number;
}

export interface ErrorInfo {
  code: string;
  message: string;
  /** Which layer the error came from (`ark.error.category`), when the payload carried a known one. */
  category?: ArkErrorCategory;
}

export interface ChatState {
  messages: (ChatMessage | AssistantMessage)[];
  streaming: boolean;
  pendingAction: PendingAction | null;
  lastSnapshot: ArkSnapshotEvent | null;
  /**
   * The working plan the model maintains with `ark_plan` this turn, as the latest `ark.plan`
   * event carried it. Null until one arrives; an empty list means the model cleared it. A new
   * user message starts a fresh turn, so the previous plan is forgotten.
   */
  workingPlan: PlanStep[] | null;
  undoResult: UndoResult | null;
  error: ErrorInfo | null;
}

export function initialChatState(): ChatState {
  return {
    messages: [],
    streaming: false,
    pendingAction: null,
    lastSnapshot: null,
    workingPlan: null,
    undoResult: null,
    error: null,
  };
}

/**
 * Keep one reference per path, in arrival order; junk rows are dropped.
 */
function dedupeReferences(references: NoteReference[]): NoteReference[] {
  const seen = new Set<string>();
  const kept: NoteReference[] = [];
  for (const ref of references) {
    if (!ref || typeof ref.path !== 'string' || ref.path.trim() === '' || seen.has(ref.path)) continue;
    seen.add(ref.path);
    kept.push({ ...ref });
  }
  return kept;
}

/**
 * Bind a streamed turn id to the assistant bubble it belongs to.
 *
 * The server announces `turn_id` on the session event and repeats it on the terminal
 * events; during a turn the last message is exactly the bubble the turn is writing, so
 * that is the one the id lands on. A message that already carries the id is left alone,
 * and a user message (or no message) means there is nothing to bind yet.
 */
function bindTurnId(state: ChatState, turnId: string | null | undefined): ChatState {
  if (!turnId) return state;
  const last = state.messages[state.messages.length - 1];
  if (!last || last.role !== 'assistant' || !('toolCalls' in last) || last.turnId) return state;
  return {
    ...state,
    messages: [...state.messages.slice(0, -1), { ...last, turnId }],
  };
}

/**
 * Apply an SSE event to the current state and return a new state.
 */
export function applyEvent(state: ChatState, event: SSEEvent): ChatState {
  if ('delta' in event) {
    // Streaming text chunk
    const last = state.messages[state.messages.length - 1];
    if (last && last.role === 'assistant' && 'toolCalls' in last) {
      return {
        ...state,
        messages: [
          ...state.messages.slice(0, -1),
          { ...last, content: last.content + event.delta },
        ],
      };
    }
    // Start a new assistant message
    return {
      ...state,
      messages: [
        ...state.messages,
        { role: 'assistant', content: event.delta, toolCalls: [] },
      ],
    };
  }

  switch (event.type) {
    case 'ark.session': {
      // session_id tracked elsewhere; the turn id binds to the reply bubble.
      return bindTurnId(state, event.turn_id);
    }

    case 'ark.steer': {
      // The server merged the interjection into the conversation between two tool batches.
      // It becomes a user message here; the chunk handler starts a fresh assistant bubble
      // for whatever the model answers next, so the transcript reads in true order.
      return {
        ...state,
        messages: [...state.messages, { role: 'user' as const, content: event.message }],
      };
    }

    case 'ark.tool_call': {
      const last = state.messages[state.messages.length - 1];
      if (last && last.role === 'assistant' && 'toolCalls' in last) {
        return {
          ...state,
          messages: [
            ...state.messages.slice(0, -1),
            {
              ...last,
              toolCalls: [
                ...last.toolCalls,
                {
                  call_id: event.call_id,
                  tool: event.tool,
                  arguments: event.arguments,
                  expanded: false,
                },
              ],
            },
          ],
        };
      }
      return state;
    }

    case 'ark.tool_result': {
      const last = state.messages[state.messages.length - 1];
      if (last && last.role === 'assistant' && 'toolCalls' in last) {
        const toolCalls = last.toolCalls.map((tc) =>
          tc.call_id === event.call_id
            ? {
                ...tc,
                result: {
                  ok: event.ok,
                  state: event.state,
                  result: event.result,
                  durationMs: event.duration_ms,
                },
              }
            : tc
        );
        return {
          ...state,
          messages: [
            ...state.messages.slice(0, -1),
            { ...last, toolCalls },
          ],
        };
      }
      return state;
    }

    case 'ark.references': {
      // The server dedupes by path already; the panel dedupes again, so a repeated path in the
      // stream can never draw a second chip. References may precede the first token: the
      // assistant message opens here so the chips have a bubble to sit above.
      const references = dedupeReferences(event.references);
      if (references.length === 0) return state;
      const last = state.messages[state.messages.length - 1];
      if (last && last.role === 'assistant' && 'toolCalls' in last) {
        return {
          ...state,
          messages: [
            ...state.messages.slice(0, -1),
            { ...last, references: dedupeReferences([...(last.references ?? []), ...references]) },
          ],
        };
      }
      return {
        ...state,
        messages: [...state.messages, { role: 'assistant', content: '', toolCalls: [], references }],
      };
    }

    case 'ark.pending_action':
      return bindTurnId(
        {
          ...state,
          streaming: false,
          pendingAction: {
            action_id: event.action_id,
            tool: event.tool,
            arguments: event.arguments,
            summary: event.summary,
            state: 'pending',
          },
        },
        event.turn_id
      );

    case 'ark.snapshot':
      return bindTurnId(
        {
          ...state,
          lastSnapshot: event,
          undoResult: null,
        },
        event.turn_id
      );

    case 'ark.error': {
      // The contract is the unified `{code, message, category?, turn_id?}`; the legacy
      // heterogeneous `{error, category}` payload survives only in legacy/external senders.
      // Both are read defensively — a payload missing every field degrades to an unknown
      // error instead of throwing, and only a category the contract knows is carried on,
      // so the panel never shows a made-up layer.
      const category: ArkErrorCategory | undefined = (ERROR_CATEGORIES as readonly string[])
        .includes(event.category ?? '')
        ? (event.category as ArkErrorCategory)
        : undefined;
      return bindTurnId(
        {
          ...state,
          streaming: false,
          error: {
            code: event.code ?? event.category ?? 'unknown',
            message: event.message ?? event.error ?? '',
            ...(category !== undefined ? { category } : {}),
          },
        },
        event.turn_id
      );
    }

    case 'ark.plan':
      return {
        ...state,
        workingPlan: event.steps,
      };

    case 'ark.failover': {
      // A pre-first-delta switch: the notice rides the turn's reply bubble — created empty
      // when no text has streamed yet (mirroring references), so the trace can render it.
      // Every field is read defensively: a malformed frame degrades to blanks, never throws.
      const notice: FailoverNotice = {
        failedModel: typeof event.failed_model === 'string' ? event.failed_model : '',
        nextModel: typeof event.next_model === 'string' && event.next_model !== '' ? event.next_model : null,
        category: typeof event.category === 'string' ? event.category : '',
        detail: typeof event.detail === 'string' ? event.detail : '',
        at: typeof event.at === 'string' ? event.at : undefined,
      };
      const last = state.messages[state.messages.length - 1];
      if (last && last.role === 'assistant' && 'toolCalls' in last) {
        return {
          ...state,
          messages: [
            ...state.messages.slice(0, -1),
            { ...last, failovers: [...(last.failovers ?? []), notice] },
          ],
        };
      }
      return {
        ...state,
        messages: [
          ...state.messages,
          { role: 'assistant', content: '', toolCalls: [], failovers: [notice] },
        ],
      };
    }

    default:
      return state;
  }
}

/**
 * Toggle expanded state for a tool call.
 */
export function toggleToolCall(state: ChatState, callId: string): ChatState {
  const last = state.messages[state.messages.length - 1];
  if (last && last.role === 'assistant' && 'toolCalls' in last) {
    const toolCalls = last.toolCalls.map((tc) =>
      tc.call_id === callId ? { ...tc, expanded: !tc.expanded } : tc
    );
    return {
      ...state,
      messages: [
        ...state.messages.slice(0, -1),
        { ...last, toolCalls },
      ],
    };
  }
  return state;
}

/**
 * Update pending action state after approval/rejection/expiry.
 */
export function updateActionState(
  state: ChatState,
  newState: 'approved' | 'rejected' | 'expired'
): ChatState {
  if (!state.pendingAction) return state;
  return {
    ...state,
    pendingAction: { ...state.pendingAction, state: newState },
  };
}

/**
 * Add a user message to the state.
 */
export function addUserMessage(state: ChatState, content: string): ChatState {
  return {
    ...state,
    messages: [...state.messages, { role: 'user', content }],
    streaming: true,
    error: null,
    // A new message is a new turn: the server cleared the working plan when the last one ended.
    workingPlan: null,
  };
}

/**
 * Mark streaming as started.
 */
export function startStreaming(state: ChatState): ChatState {
  return { ...state, streaming: true };
}

/**
 * Mark streaming as stopped.
 */
export function stopStreaming(state: ChatState): ChatState {
  return { ...state, streaming: false };
}

/**
 * Set undo result after calling undo tool.
 */
export function setUndoResult(
  state: ChatState,
  result: UndoResult
): ChatState {
  return { ...state, undoResult: result, lastSnapshot: null };
}

/**
 * Clear error.
 */
export function clearError(state: ChatState): ChatState {
  return { ...state, error: null };
}

/**
 * Reset to initial state for a new conversation.
 */
export function resetChatState(): ChatState {
  return initialChatState();
}

/**
 * Rebuild the panel's state from a saved session.
 *
 * A saved turn keeps who said what and which tools ran, not their arguments or output: replaying a
 * stale search result into a later turn would mislead the model, and the full body is in the trace
 * under the same `turn_id`. So a restored trace shows the steps it took, not what they returned.
 */
/** What pressing Enter means right now: nothing, a normal send, or a mid-turn interjection. */
export type ComposerAction = 'none' | 'send' | 'steer';

/**
 * Route the composer's Enter press. While a turn runs, the same text is a `steer` — the
 * server merges it between tool batches without cutting the stream — and idle text is a
 * normal message. Empty text is never anything.
 */
export function composerAction(streaming: boolean, text: string): ComposerAction {
  if (text.trim() === '') return 'none';
  return streaming ? 'steer' : 'send';
}

export function restoreChatState(record: SessionRecord): ChatState {
  const messages: (ChatMessage | AssistantMessage)[] = [];
  for (const turn of record.turns) {
    const user = turn.user ?? '';
    if (user.trim() !== '') {
      messages.push({ role: 'user', content: user });
    }
    const tools = turn.tools ?? [];
    const answer = turn.assistant ?? '';
    if (answer === '' && tools.length === 0) continue;
    messages.push({
      role: 'assistant',
      content: answer,
      turnId: turn.turn_id,
      toolCalls: tools.map((tool, index) => ({
        call_id: `${turn.turn_id ?? record.session_id}-${index}`,
        tool: tool.tool,
        arguments: '',
        result: { ok: tool.ok, result: '' },
        expanded: false,
      })),
    });
  }
  return { ...initialChatState(), messages };
}
