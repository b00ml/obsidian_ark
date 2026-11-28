import { describe, expect, it } from 'vitest';
import type { SSEEvent } from '../chatClient';
import type { ChatState } from '../chatModel';
import { deltaTarget, planStreamAction, rebuildsFor } from '../streamUpdate';

const delta = (text: string): SSEEvent => ({ delta: text });
const session: SSEEvent = { type: 'ark.session', session_id: 's1', thread: null };
const toolCall: SSEEvent = { type: 'ark.tool_call', call_id: 'c1', tool: 'search', arguments: {} };
const toolResult: SSEEvent = { type: 'ark.tool_result', call_id: 'c1', ok: true, result: 'ok' };
const snapshot: SSEEvent = { type: 'ark.snapshot', commit: 'abc123', files: 2 };
const references: SSEEvent = { type: 'ark.references', references: [{ path: 'notes/a.md' }] };
const pending: SSEEvent = { type: 'ark.pending_action', action_id: 'a1', tool: 'write', arguments: {} };
const error: SSEEvent = { type: 'ark.error', code: 'model', message: 'boom' };
const failover: SSEEvent = {
  type: 'ark.failover',
  failed_model: 'primary-model',
  category: 'upstream',
  detail: '上游 503',
  next_model: 'backup-model',
  at: '2026-11-29T00:00:00Z',
};

describe('planStreamAction', () => {
  it('skips events that changed nothing on screen', () => {
    expect(planStreamAction(session, false, true)).toEqual({ kind: 'skip' });
    expect(planStreamAction(delta('a'), false, true)).toEqual({ kind: 'skip' });
  });

  it('never rebuilds for a token once a bubble exists', () => {
    expect(planStreamAction(delta('a'), true, true)).toEqual({ kind: 'append-delta', delta: 'a' });
  });

  it('creates the bubble for the first token of a turn', () => {
    expect(planStreamAction(delta('a'), true, false)).toEqual({ kind: 'create-bubble' });
  });

  it('maps each structural event to the element it touches', () => {
    expect(planStreamAction(toolCall, true, true)).toEqual({ kind: 'tool-call', callId: 'c1' });
    expect(planStreamAction(toolResult, true, true)).toEqual({ kind: 'tool-result', callId: 'c1' });
    expect(planStreamAction(snapshot, true, true)).toEqual({ kind: 'snapshot' });
    expect(planStreamAction(references, true, true)).toEqual({ kind: 'references' });
    expect(planStreamAction(pending, true, true)).toEqual({ kind: 'pending-action' });
    expect(planStreamAction(error, true, true)).toEqual({ kind: 'error' });
  });

  it('gives ark.failover its own action, so the switch is never silently dropped', () => {
    expect(planStreamAction(failover, true, true)).toEqual({ kind: 'failover' });
  });

  it('skips a session event even when it advances the view', () => {
    expect(planStreamAction(session, true, false)).toEqual({ kind: 'skip' });
  });
});

describe('rebuildsFor', () => {
  it('is zero for a plain reply of any length', () => {
    const tokens = Array.from({ length: 500 }, (_, i) => delta(`t${i}`));
    expect(rebuildsFor(tokens, true)).toBe(0);
  });

  it('counts exactly one rebuild when the turn starts without a bubble', () => {
    const tokens = Array.from({ length: 500 }, (_, i) => delta(`t${i}`));
    expect(rebuildsFor(tokens)).toBe(1);
  });

  it('is unaffected by tool calls and snapshots mid-turn', () => {
    const events = [delta('a'), toolCall, toolResult, delta('b'), snapshot, delta('c')];
    expect(rebuildsFor(events, true)).toBe(0);
  });

  it('is unaffected by reference chips, before or after the bubble exists', () => {
    expect(rebuildsFor([references, delta('a')])).toBe(1);
    expect(rebuildsFor([delta('a'), references, toolCall, delta('b')], true)).toBe(0);
  });

  it('is zero for an empty stream', () => {
    expect(rebuildsFor([])).toBe(0);
  });
});

describe('deltaTarget', () => {
  const stateWith = (messages: ChatState['messages']): ChatState => ({
    messages,
    streaming: true,
    pendingAction: null,
    lastSnapshot: null,
    workingPlan: null,
    undoResult: null,
    error: null,
  });

  it('continues an assistant message', () => {
    expect(deltaTarget(stateWith([{ role: 'assistant', content: 'a', toolCalls: [] }]))).toBe('continue');
  });

  it('opens a new turn after a user message', () => {
    expect(deltaTarget(stateWith([{ role: 'user', content: 'hi' }]))).toBe('new');
  });

  it('reports none for an empty conversation', () => {
    expect(deltaTarget(stateWith([]))).toBe('none');
  });
});
