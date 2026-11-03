import { describe, expect, it } from 'vitest';
import {
  type ChatState,
  addUserMessage,
  applyEvent,
  initialChatState,
  resetChatState,
  setUndoResult,
  startStreaming,
  stopStreaming,
  toggleToolCall,
  updateActionState,
} from '../chatModel';

describe('initialChatState', () => {
  it('returns empty state', () => {
    const state = initialChatState();
    expect(state.messages).toEqual([]);
    expect(state.streaming).toBe(false);
    expect(state.pendingAction).toBeNull();
    expect(state.lastSnapshot).toBeNull();
    expect(state.undoResult).toBeNull();
    expect(state.error).toBeNull();
  });
});

describe('addUserMessage', () => {
  it('appends a user message and starts streaming', () => {
    const state = initialChatState();
    const next = addUserMessage(state, 'Hello');
    expect(next.messages).toHaveLength(1);
    expect(next.messages[0]).toEqual({ role: 'user', content: 'Hello' });
    expect(next.streaming).toBe(true);
    expect(next.error).toBeNull();
  });
});

describe('applyEvent', () => {
  it('starts a new assistant message on first delta', () => {
    const state = initialChatState();
    const next = applyEvent(state, { delta: 'Hi' });
    expect(next.messages).toHaveLength(1);
    expect(next.messages[0]).toMatchObject({ role: 'assistant', content: 'Hi', toolCalls: [] });
  });

  it('appends to the current assistant message', () => {
    let state = initialChatState();
    state = applyEvent(state, { delta: 'Hello' });
    state = applyEvent(state, { delta: ' world' });
    expect(state.messages).toHaveLength(1);
    expect(state.messages[0]).toMatchObject({ content: 'Hello world' });
  });

  it('adds tool calls to the current assistant message', () => {
    let state = initialChatState();
    state = applyEvent(state, { delta: 'Searching...' });
    state = applyEvent(state, { type: 'ark.tool_call', call_id: 'c1', tool: 'search', arguments: '{}' });
    const last = state.messages[state.messages.length - 1];
    expect(last).toMatchObject({
      role: 'assistant',
      content: 'Searching...',
      toolCalls: [{ call_id: 'c1', tool: 'search', arguments: '{}', expanded: false }],
    });
  });

  it('attaches result to the matching tool call', () => {
    let state = initialChatState();
    state = applyEvent(state, { delta: '' });
    state = applyEvent(state, { type: 'ark.tool_call', call_id: 'c1', tool: 'search', arguments: '{}' });
    state = applyEvent(state, { type: 'ark.tool_result', call_id: 'c1', ok: true, result: 'Found 3' });
    const last: any = state.messages[state.messages.length - 1];
    expect(last.toolCalls[0].result).toEqual({ ok: true, result: 'Found 3' });
  });

  it('sets pending action and stops streaming', () => {
    const state = initialChatState();
    const next = applyEvent(state, {
      type: 'ark.pending_action',
      action_id: 'a1',
      tool: 'write',
      arguments: '{"path":"a.md"}',
    });
    expect(next.pendingAction).toEqual({
      action_id: 'a1',
      tool: 'write',
      arguments: '{"path":"a.md"}',
      state: 'pending',
    });
    expect(next.streaming).toBe(false);
  });

  it('sets last snapshot and clears undo result', () => {
    const state = { ...initialChatState(), undoResult: { commit: 'old', files: 1 } };
    const next = applyEvent(state, { type: 'ark.snapshot', commit: 'abc123', files: 2 });
    expect(next.lastSnapshot).toEqual({ type: 'ark.snapshot', commit: 'abc123', files: 2 });
    expect(next.undoResult).toBeNull();
  });

  it('sets error and stops streaming', () => {
    const state = initialChatState();
    const next = applyEvent(state, { type: 'ark.error', code: 'budget', message: 'Exceeded' });
    expect(next.error).toEqual({ code: 'budget', message: 'Exceeded' });
    expect(next.streaming).toBe(false);
  });
});

describe('toggleToolCall', () => {
  it('toggles expanded state of the matching tool call', () => {
    let state = initialChatState();
    state = applyEvent(state, { delta: '' });
    state = applyEvent(state, { type: 'ark.tool_call', call_id: 'c1', tool: 'search', arguments: '{}' });
    expect((state.messages[0] as any).toolCalls[0].expanded).toBe(false);

    state = toggleToolCall(state, 'c1');
    expect((state.messages[0] as any).toolCalls[0].expanded).toBe(true);

    state = toggleToolCall(state, 'c1');
    expect((state.messages[0] as any).toolCalls[0].expanded).toBe(false);
  });
});

describe('updateActionState', () => {
  it('updates pending action state', () => {
    const state: ChatState = {
      ...initialChatState(),
      pendingAction: { action_id: 'a1', tool: 'write', arguments: '{}', state: 'pending' },
    };
    const next = updateActionState(state, 'approved');
    expect(next.pendingAction!.state).toBe('approved');
  });

  it('does nothing when no pending action', () => {
    const state = initialChatState();
    const next = updateActionState(state, 'approved');
    expect(next.pendingAction).toBeNull();
  });
});

describe('setUndoResult', () => {
  it('sets undo result and clears snapshot', () => {
    const state: ChatState = {
      ...initialChatState(),
      lastSnapshot: { type: 'ark.snapshot', commit: 'abc', files: 2 },
    };
    const next = setUndoResult(state, { commit: 'abc', files: 2 });
    expect(next.undoResult).toEqual({ commit: 'abc', files: 2 });
    expect(next.lastSnapshot).toBeNull();
  });
});

describe('startStreaming and stopStreaming', () => {
  it('toggles streaming flag', () => {
    let state = initialChatState();
    expect(state.streaming).toBe(false);

    state = startStreaming(state);
    expect(state.streaming).toBe(true);

    state = stopStreaming(state);
    expect(state.streaming).toBe(false);
  });
});

describe('resetChatState', () => {
  it('returns to initial state', () => {
    const busy: ChatState = {
      messages: [{ role: 'user', content: 'test' }],
      streaming: true,
      pendingAction: { action_id: 'a1', tool: 'write', arguments: '{}', state: 'pending' },
      lastSnapshot: { type: 'ark.snapshot', commit: 'abc', files: 1 },
      undoResult: null,
      error: null,
    };
    expect(busy).not.toEqual(initialChatState());
    const next = resetChatState();
    expect(next).toEqual(initialChatState());
    expect(next.messages).toEqual([]);
  });
});
