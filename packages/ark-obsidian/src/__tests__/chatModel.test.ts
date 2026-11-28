import { describe, expect, it } from 'vitest';
import type { PlanStep } from '../chatClient';
import {
  type ChatState,
  addUserMessage,
  applyEvent,
  composerAction,
  initialChatState,
  resetChatState,
  restoreChatState,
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
  it('stores the working plan from ark.plan and replaces it on every update', () => {
    const steps: PlanStep[] = [
      { title: '读主线笔记', status: 'in_progress', anchor: 'note.md 第 1-3 行' },
      { title: '写综述', status: 'pending' },
    ];
    let state = applyEvent(initialChatState(), { type: 'ark.plan', steps });
    expect(state.workingPlan).toEqual(steps);
    state = applyEvent(state, { type: 'ark.plan', steps: [{ title: '写综述', status: 'done' }] });
    expect(state.workingPlan).toEqual([{ title: '写综述', status: 'done' }]);
  });

  it('keeps an explicitly emptied plan, so a clear is visible', () => {
    let state = applyEvent(initialChatState(), {
      type: 'ark.plan',
      steps: [{ title: '读笔记', status: 'pending' }],
    });
    state = applyEvent(state, { type: 'ark.plan', steps: [] });
    expect(state.workingPlan).toEqual([]);
  });

  it('forgets the plan when the user starts the next message', () => {
    let state = applyEvent(initialChatState(), {
      type: 'ark.plan',
      steps: [{ title: '读笔记', status: 'pending' }],
    });
    state = addUserMessage(state, '换个问题');
    expect(state.workingPlan).toBeNull();
  });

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
    state = applyEvent(state, { type: 'ark.tool_call', call_id: 'c1', tool: 'search', arguments: {} });
    const last = state.messages[state.messages.length - 1];
    expect(last).toMatchObject({
      role: 'assistant',
      content: 'Searching...',
      toolCalls: [{ call_id: 'c1', tool: 'search', arguments: {}, expanded: false }],
    });
  });

  it('attaches result to the matching tool call', () => {
    let state = initialChatState();
    state = applyEvent(state, { delta: '' });
    state = applyEvent(state, { type: 'ark.tool_call', call_id: 'c1', tool: 'search', arguments: {} });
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
      arguments: { path: 'a.md' },
    });
    expect(next.pendingAction).toEqual({
      action_id: 'a1',
      tool: 'write',
      arguments: { path: 'a.md' },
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

  it('carries the unified contract shape whole: code, message, category and turn id', () => {
    // A bubble first, so the turn id has something to bind to (a turn id binds to the reply
    // bubble, not to the state).
    const state = applyEvent(initialChatState(), { delta: '回答' });
    const next = applyEvent(state, {
      type: 'ark.error',
      code: 'model',
      message: '模型调用失败：401',
      category: 'model',
      turn_id: 'turn-abc',
    });
    expect(next.error).toEqual({
      code: 'model',
      message: '模型调用失败：401',
      category: 'model',
    });
    expect(next.streaming).toBe(false);
    const last: any = next.messages[next.messages.length - 1];
    expect(last.turnId).toBe('turn-abc');
  });

  it('still reads the legacy {error, category} payload defensively, without throwing', () => {
    // The unified contract replaced this shape on the wire, but a legacy or external sender
    // may still produce it; the reader degrades instead of crashing the panel.
    const next = applyEvent(initialChatState(), {
      type: 'ark.error',
      turn_id: 't1',
      error: 'model error: 401 from upstream',
      category: 'model',
    } as unknown as Parameters<typeof applyEvent>[1]);
    expect(next.error).toEqual({
      code: 'model',
      message: 'model error: 401 from upstream',
      category: 'model',
    });
    expect(next.streaming).toBe(false);
  });

  it('never throws on a payload missing every field, and degrades to an unknown error', () => {
    const next = applyEvent(initialChatState(), {
      type: 'ark.error',
    } as unknown as Parameters<typeof applyEvent>[1]);
    expect(next.error).toEqual({ code: 'unknown', message: '' });
    expect(next.streaming).toBe(false);
  });

  it('drops a category the contract does not know, rather than showing a made-up layer', () => {
    const next = applyEvent(initialChatState(), {
      type: 'ark.error',
      code: 'weird',
      message: '外部发送方',
      category: 'martian',
      turn_id: 't1',
    } as unknown as Parameters<typeof applyEvent>[1]);
    expect(next.error).toEqual({ code: 'weird', message: '外部发送方' });
  });

  it('opens the assistant bubble when references precede the first token', () => {
    const state = initialChatState();
    const next = applyEvent(state, {
      type: 'ark.references',
      references: [{ path: 'notes/a.md', title: 'A', section: 'notes/a.md > ## 背景' }],
    });
    expect(next.messages).toHaveLength(1);
    expect(next.messages[0]).toEqual({
      role: 'assistant',
      content: '',
      toolCalls: [],
      references: [{ path: 'notes/a.md', title: 'A', section: 'notes/a.md > ## 背景' }],
    });
  });

  it('merges references into the current assistant message and dedupes by path', () => {
    let state = applyEvent(initialChatState(), { delta: 'Hi' });
    state = applyEvent(state, {
      type: 'ark.references',
      references: [{ path: 'a.md' }, { path: 'b.md', section: 'b.md > ## 记录' }],
    });
    state = applyEvent(state, {
      type: 'ark.references',
      references: [{ path: 'a.md' }, { path: 'c.md' }],
    });
    const last: any = state.messages[state.messages.length - 1];
    expect(last.content).toBe('Hi');
    expect(last.references.map((r: any) => r.path)).toEqual(['a.md', 'b.md', 'c.md']);
  });

  it('keeps the state identical for an empty or junk references batch', () => {
    const state = applyEvent(initialChatState(), { delta: 'Hi' });
    const empty = applyEvent(state, { type: 'ark.references', references: [] });
    expect(empty).toBe(state);
    const junk = applyEvent(state, { type: 'ark.references', references: [{ path: '' }, { path: '   ' }] });
    expect(junk).toBe(state);
  });

  it('records ark.failover on the reply bubble, creating it when no text has streamed yet', () => {
    // The switch happens before any body text, so the notice lands on a fresh empty
    // assistant message (mirroring references) and the trace has a home to render into.
    const next = applyEvent(initialChatState(), {
      type: 'ark.failover',
      failed_model: 'primary-model',
      category: 'upstream',
      detail: '上游 503',
      next_model: 'backup-model',
      at: '2026-11-29T00:00:00Z',
    });
    expect(next.messages).toHaveLength(1);
    const bubble: any = next.messages[0];
    expect(bubble.role).toBe('assistant');
    expect(bubble.content).toBe('');
    expect(bubble.failovers).toEqual([{
      failedModel: 'primary-model',
      nextModel: 'backup-model',
      category: 'upstream',
      detail: '上游 503',
      at: '2026-11-29T00:00:00Z',
    }]);
  });

  it('appends a failover to the streaming assistant message, and no candidate means null', () => {
    let state = applyEvent(initialChatState(), { delta: '回答' });
    state = applyEvent(state, {
      type: 'ark.failover',
      failed_model: 'primary-model',
      category: 'auth',
      detail: 'token 被拒绝',
      at: '2026-11-29T00:00:00Z',
    });
    const last: any = state.messages[state.messages.length - 1];
    expect(last.content).toBe('回答');
    expect(last.failovers).toEqual([{
      failedModel: 'primary-model',
      nextModel: null,
      category: 'auth',
      detail: 'token 被拒绝',
      at: '2026-11-29T00:00:00Z',
    }]);
  });
});

describe('toggleToolCall', () => {
  it('toggles expanded state of the matching tool call', () => {
    let state = initialChatState();
    state = applyEvent(state, { delta: '' });
    state = applyEvent(state, { type: 'ark.tool_call', call_id: 'c1', tool: 'search', arguments: {} });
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
      pendingAction: { action_id: 'a1', tool: 'write', arguments: {}, state: 'pending' },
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
      pendingAction: { action_id: 'a1', tool: 'write', arguments: {}, state: 'pending' },
      lastSnapshot: { type: 'ark.snapshot', commit: 'abc', files: 1 },
      workingPlan: null,
      undoResult: null,
      error: null,
    };
    expect(busy).not.toEqual(initialChatState());
    const next = resetChatState();
    expect(next).toEqual(initialChatState());
    expect(next.messages).toEqual([]);
  });
});

describe('restoreChatState', () => {
  it('replays who said what, in order', () => {
    const state = restoreChatState({
      session_id: 's1',
      title: '整理收件箱',
      turns: [
        { turn_id: 't1', user: '你好', assistant: '你好，需要什么？' },
        { turn_id: 't2', user: '整理一下', assistant: '整理好了' },
      ],
    });

    expect(state.messages).toEqual([
      { role: 'user', content: '你好' },
      { role: 'assistant', content: '你好，需要什么？', toolCalls: [], turnId: 't1' },
      { role: 'user', content: '整理一下' },
      { role: 'assistant', content: '整理好了', toolCalls: [], turnId: 't2' },
    ]);
    expect(state.streaming).toBe(false);
    expect(state.pendingAction).toBeNull();
  });

  it('shows the steps a saved turn took, without their bodies', () => {
    const state = restoreChatState({
      session_id: 's1',
      title: '',
      turns: [
        {
          turn_id: 't1',
          user: '三体讲了什么',
          assistant: '关于三体……',
          tools: [
            { tool: 'mcp__ark-core__search', ok: true },
            { tool: 'mcp__ark-core__write', ok: false },
          ],
        },
      ],
    });

    const answer = state.messages[1];
    expect(answer.role).toBe('assistant');
    // `role` alone cannot tell the two message shapes apart: both may be an assistant.
    if (!('toolCalls' in answer)) throw new Error('expected an assistant message with tool calls');
    expect(answer.toolCalls).toHaveLength(2);
    expect(answer.toolCalls[0].call_id).toBe('t1-0');
    expect(answer.toolCalls[0].result).toEqual({ ok: true, result: '' });
    expect(answer.toolCalls[1].result?.ok).toBe(false);
  });

  it('keeps a question whose answer never arrived', () => {
    const state = restoreChatState({
      session_id: 's1',
      title: '',
      turns: [{ turn_id: 't1', user: '还在吗', assistant: '', error: 'model error' }],
    });
    expect(state.messages).toEqual([{ role: 'user', content: '还在吗' }]);
  });

  it('drops a turn that said nothing at all', () => {
    const state = restoreChatState({
      session_id: 's1',
      title: '',
      turns: [{ turn_id: 't1', user: '   ', assistant: '' }],
    });
    expect(state.messages).toEqual([]);
  });
});

describe('turn id binding', () => {
  function assistantState(): ChatState {
    let state = initialChatState();
    state = addUserMessage(state, '帮我查一下');
    state = applyEvent(state, { delta: '答案是' });
    return state;
  }

  it('binds the turn id from the terminal snapshot to the reply bubble', () => {
    const state = applyEvent(assistantState(), {
      type: 'ark.snapshot',
      commit: null,
      files: 0,
      turn_id: 'turn-1',
    });
    expect(state.messages[state.messages.length - 1]).toMatchObject({ turnId: 'turn-1' });
  });

  it('does not bind while the last message is the user prompt (ark.session arrives first)', () => {
    let state = addUserMessage(initialChatState(), '你好');
    state = applyEvent(state, { type: 'ark.session', session_id: 's1', thread: null, turn_id: 'turn-2' });
    expect(state.messages[state.messages.length - 1]).toMatchObject({ role: 'user' });

    // The reply the turn then writes picks the id up from the terminal snapshot.
    state = applyEvent(state, { delta: '你好' });
    state = applyEvent(state, { type: 'ark.snapshot', commit: null, files: 0, turn_id: 'turn-2' });
    expect(state.messages[state.messages.length - 1]).toMatchObject({ turnId: 'turn-2' });
  });

  it('binds from ark.error too, so a failed turn still names its turn', () => {
    const state = applyEvent(assistantState(), {
      type: 'ark.error',
      code: 'model',
      message: 'boom',
      turn_id: 'turn-3',
    });
    expect(state.messages[state.messages.length - 1]).toMatchObject({ turnId: 'turn-3' });
  });

  it('binds only once: a later event with the same id leaves the message untouched', () => {
    const bound = applyEvent(assistantState(), {
      type: 'ark.snapshot',
      commit: null,
      files: 0,
      turn_id: 'turn-1',
    });
    const again = applyEvent(bound, {
      type: 'ark.snapshot',
      commit: null,
      files: 0,
      turn_id: 'turn-1',
    });
    expect(again.messages[again.messages.length - 1]).toBe(bound.messages[bound.messages.length - 1]);
  });
});

describe('ark.steer and the composer route', () => {
  it('renders an interjection as a user message; the next chunks start a fresh bubble', () => {
    let state = initialChatState();
    state = applyEvent(state, { delta: '先看这一部分…' });
    state = applyEvent(state, { type: 'ark.steer', message: '优先看 spec 目录', turn_id: 't1' });
    expect(state.messages[state.messages.length - 1]).toEqual({ role: 'user', content: '优先看 spec 目录' });
    state = applyEvent(state, { delta: '收到，改看 spec。' });
    expect(state.messages[state.messages.length - 1]).toMatchObject({
      role: 'assistant',
      content: '收到，改看 spec。',
    });
    expect(state.messages[state.messages.length - 2]).toEqual({ role: 'user', content: '优先看 spec 目录' });
  });

  it('routes the composer: empty is none, idle text sends, running text steers', () => {
    expect(composerAction(false, '')).toBe('none');
    expect(composerAction(false, '   ')).toBe('none');
    expect(composerAction(false, '查一下')).toBe('send');
    expect(composerAction(true, '')).toBe('none');
    expect(composerAction(true, '先别写文件')).toBe('steer');
  });
});
