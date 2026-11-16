/**
 * Chat state: messages, streaming, tool calls, confirmations, snapshots, errors.
 */

import type { ArkSnapshotEvent, ChatMessage, SSEEvent } from './chatClient';

export interface ToolResult {
  ok: boolean;
  result: string;
  /** How long the tool ran, when the server reports it. */
  durationMs?: number;
}

export interface ToolCall {
  call_id: string;
  tool: string;
  arguments: string;
  result?: ToolResult;
  expanded: boolean;
}

export interface PendingAction {
  action_id: string;
  tool: string;
  arguments: string;
  state: 'pending' | 'approved' | 'rejected' | 'expired';
}

export interface AssistantMessage {
  role: 'assistant';
  content: string;
  toolCalls: ToolCall[];
}

export interface UndoResult {
  commit: string;
  files: number;
}

export interface ErrorInfo {
  code: string;
  message: string;
}

export interface ChatState {
  messages: (ChatMessage | AssistantMessage)[];
  streaming: boolean;
  pendingAction: PendingAction | null;
  lastSnapshot: ArkSnapshotEvent | null;
  undoResult: UndoResult | null;
  error: ErrorInfo | null;
}

export function initialChatState(): ChatState {
  return {
    messages: [],
    streaming: false,
    pendingAction: null,
    lastSnapshot: null,
    undoResult: null,
    error: null,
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
    case 'ark.session':
      return state; // session_id tracked elsewhere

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
            ? { ...tc, result: { ok: event.ok, result: event.result } }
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

    case 'ark.pending_action':
      return {
        ...state,
        streaming: false,
        pendingAction: {
          action_id: event.action_id,
          tool: event.tool,
          arguments: event.arguments,
          state: 'pending',
        },
      };

    case 'ark.snapshot':
      return {
        ...state,
        lastSnapshot: event,
        undoResult: null,
      };

    case 'ark.error':
      return {
        ...state,
        streaming: false,
        error: { code: event.code, message: event.message },
      };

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
