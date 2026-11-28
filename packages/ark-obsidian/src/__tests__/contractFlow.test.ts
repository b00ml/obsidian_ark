/**
 * Snapshot-fixture end-to-end: every `ark.*` event the committed contract snapshot
 * (`packages/ark-agent/contract.schema.json`) declares is built INTO A FIXTURE from the
 * snapshot's own field lists, then driven through the whole frontend path —
 * `parseSSE` → `applyEvent` → `planStreamAction` → the `ChatPanel` DOM.
 *
 * Where `contractGate.test.ts` is the static gate, this is the behavioural half: a field
 * the snapshot requires but the frontend stops reading stops being observable here. The
 * expected values are literals in this file (never read back out of the generated payload),
 * so renaming a snapshot field breaks an assertion instead of silently re-seeding.
 *
 * The panel-driving switch below mirrors `chatView.processStream`/`applyStructural` — the
 * view itself needs Obsidian to run, so the composition is replayed here against jsdom.
 */

import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { JSDOM } from 'jsdom';
import { describe, expect, it } from 'vitest';
import {
  ARK_EVENT_TYPES,
  parseSSE,
  type SSEEvent,
} from '../chatClient';
import { applyEvent, initialChatState, type AssistantMessage, type ChatState } from '../chatModel';
import { isAssistantMessage, ChatPanel } from '../chatPanel';
import { planStreamAction } from '../streamUpdate';

type AnySchema = Record<string, any>;

interface ContractSnapshot {
  sse_events: Record<string, AnySchema>;
}

const SNAPSHOT_PATH = fileURLToPath(
  new URL('../../../ark-agent/contract.schema.json', import.meta.url),
);
const snapshot = JSON.parse(readFileSync(SNAPSHOT_PATH, 'utf8')) as ContractSnapshot;
const EVENT_NAMES = Object.keys(snapshot.sse_events).sort();

/**
 * Literal values keyed by wire field name, per event. The snapshot decides WHICH fields a
 * fixture carries; these decide only what those fields say. An unseeded field falls back to
 * a type-based placeholder, so a snapshot addition still produces a legal payload.
 */
const EVENT_SEEDS: Record<string, Record<string, unknown>> = {
  'ark.session': { session_id: 'sess-e2e', turn_id: 'turn-e2e', thread: 'thread-e2e' },
  'ark.tool_call': { call_id: 'call-e2e', tool: 'mcp__ark-core__search', arguments: { query: '三体' } },
  'ark.tool_result': {
    tool: 'mcp__ark-core__search',
    call_id: 'call-e2e',
    ok: false,
    state: 'failed',
    result: 'Error: no such note\nstack line',
    duration_ms: 88,
  },
  'ark.pending_action': {
    action_id: 'action-e2e',
    tool: 'mcp__ark-core__write',
    arguments: { path: '收件箱/a.md' },
    summary: '写入 收件箱/a.md',
    turn_id: 'turn-e2e',
  },
  'ark.steer': { message: '先别发，改走归档流程', turn_id: 'turn-e2e' },
  'ark.snapshot': {
    commit: 'abc123e',
    files: 2,
    step: 1,
    session_id: 'sess-e2e',
    turn_id: 'turn-e2e',
    duration_ms: 420,
    usage: { prompt: 120, completion: 30 },
    totals: { input: 150, output: 30 },
  },
  'ark.error': { code: 'model', message: '模型调用失败：401', category: 'model', turn_id: 'turn-e2e' },
  'ark.references': { references: [{ path: '笔记/三体.md', title: '三体', section: '## 背景' }] },
  'ark.plan': { steps: [{ title: '读主线笔记', status: 'in_progress', anchor: 'note.md 1-3 行' }] },
  'ark.failover': {
    failed_model: 'primary-model',
    category: 'upstream',
    detail: '上游 503',
    next_model: 'backup-model',
    at: '2026-11-29T00:00:00Z',
  },
};

function resolveRef(ref: string, schemaNode: AnySchema): AnySchema | undefined {
  if (!ref.startsWith('#/')) return undefined;
  let node: AnySchema | undefined = { $defs: schemaNode.$defs };
  for (const key of ref.slice(2).split('/')) {
    node = node?.[key];
  }
  return node;
}

/** A placeholder value for an unseeded field, typed from the snapshot alone. */
function sampleValue(schema: AnySchema, schemaNode: AnySchema): unknown {
  if (schema.enum) return schema.enum[0];
  if (schema.anyOf) {
    const nonNull = (schema.anyOf as AnySchema[]).find((branch) => branch.type !== 'null');
    if (nonNull) return sampleValue(nonNull, schemaNode);
    return null;
  }
  if (schema.$ref) {
    const target = resolveRef(schema.$ref, schemaNode);
    return target ? sampleValue(target, schemaNode) : null;
  }
  switch (schema.type) {
    case 'string': return '';
    case 'integer':
    case 'number': return 0;
    case 'boolean': return false;
    case 'array': return [];
    case 'object': return {};
    default: return null;
  }
}

function buildPayload(name: string): Record<string, unknown> {
  const schema = snapshot.sse_events[name];
  const seeds = EVENT_SEEDS[name] ?? {};
  const payload: Record<string, unknown> = {};
  for (const [field, fieldSchema] of Object.entries(schema.properties ?? {})) {
    payload[field] = field in seeds ? seeds[field] : sampleValue(fieldSchema as AnySchema, schema);
  }
  return payload;
}

async function parseFrames(text: string): Promise<SSEEvent[]> {
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(text));
      controller.close();
    },
  });
  const events: SSEEvent[] = [];
  for await (const event of parseSSE(stream)) events.push(event);
  return events;
}

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;

/** Mirror of `chatView.processStream` + `applyStructural`: state and panel, event by event. */
function drive(events: SSEEvent[], panel: ChatPanel, start: ChatState): { state: ChatState; kinds: string[] } {
  let state = start;
  const kinds: string[] = [];
  for (const event of events) {
    const before = state;
    state = applyEvent(state, event);
    const changed = state !== before;
    const action = planStreamAction(event, changed, panel.hasLiveBubble);
    kinds.push(action.kind);
    switch (action.kind) {
      case 'append-delta':
        panel.appendDelta(action.delta);
        break;
      case 'create-bubble': {
        const index = state.messages.length - 1;
        const message = state.messages[index];
        if (message !== undefined && isAssistantMessage(message)) panel.ensureLiveBubble(index, message);
        break;
      }
      case 'references': {
        const index = state.messages.length - 1;
        const message = state.messages[index];
        if (message !== undefined && isAssistantMessage(message)) {
          panel.ensureLiveBubble(index, message);
          panel.addReferences(message.references ?? []);
        }
        break;
      }
      case 'failover': {
        const index = state.messages.length - 1;
        const last = state.messages[index];
        if (last !== undefined && isAssistantMessage(last)) {
          const notice = last.failovers?.[last.failovers.length - 1];
          if (notice !== undefined) {
            panel.ensureLiveBubble(index, last);
            panel.addFailover(notice);
          }
        }
        break;
      }
      case 'tool-call': {
        const last = state.messages[state.messages.length - 1];
        if (last !== undefined && isAssistantMessage(last)) {
          const call = last.toolCalls[last.toolCalls.length - 1];
          if (call !== undefined) panel.addToolCall(call);
        }
        break;
      }
      case 'tool-result': {
        const last = state.messages[state.messages.length - 1];
        if (last !== undefined && isAssistantMessage(last)) {
          const call = last.toolCalls.find((c) => c.call_id === action.callId);
          if (call !== undefined) panel.setToolResult(call);
        }
        break;
      }
      case 'snapshot': {
        const snap = event as Extract<SSEEvent, { type: 'ark.snapshot' }>;
        if (typeof snap.step === 'number') {
          panel.setStep(snap.step, {
            durationMs: snap.duration_ms,
            inputTokens: snap.usage?.prompt,
            outputTokens: snap.usage?.completion,
          });
        }
        if (snap.totals !== undefined) panel.setTurnTotals(snap.totals.input, snap.totals.output);
        break;
      }
      default:
        // `skip`, `error`, `pending-action`: the error/pending rendering needs the Obsidian
        // view shell (`createDiv`), so the flow test asserts those on state level.
        break;
    }
  }
  return { state, kinds };
}

describe('contract flow: the snapshot’s ten events through the whole frontend path', () => {
  it('covers every snapshot event, end to end, with nothing dropped', async () => {
    // The order is a plausible turn: the failover fires before any body text, tools settle
    // mid-turn, text streams, a write pauses for approval, the user interjects, the snapshot
    // closes it and a unified error names the end.
    const order = [
      'ark.session',
      'ark.failover',
      'ark.references',
      'ark.plan',
      'ark.tool_call',
      'ark.tool_result',
      'ark.pending_action',
      'ark.steer',
      'ark.snapshot',
      'ark.error',
    ];
    expect(order.length).toBe(EVENT_NAMES.length);
    const payloads = new Map(order.map((name) => [name, buildPayload(name)]));

    const frames = order
      .map((name) => `event: ${name}\ndata: ${JSON.stringify(payloads.get(name))}\n\n`)
      .join('');
    // One text delta after the tools have settled, so the bubble has body text.
    const streamText = frames.replace(
      'event: ark.pending_action',
      'data: {"choices":[{"delta":{"content":"回答正文"}}]}\n\nevent: ark.pending_action',
    );

    const parsed = await parseFrames(streamText);

    // 1. parseSSE: every snapshot event survives, carrying every field the snapshot built.
    const parsedByName = new Map<string, SSEEvent>();
    for (const event of parsed) {
      if ('type' in event) parsedByName.set(event.type, event);
    }
    for (const name of EVENT_NAMES) {
      const event = parsedByName.get(name);
      expect(event, `${name} must survive parseSSE`).toBeDefined();
      expect(event).toEqual({ type: name, ...payloads.get(name) });
    }
    const seenTypes = [...parsedByName.keys()].sort();
    expect(seenTypes).toEqual(EVENT_NAMES);
    expect(seenTypes).toEqual([...ARK_EVENT_TYPES].sort());

    // 2. state + panel: the full composition, driven exactly like the view drives it.
    const root = doc.createElement('div');
    doc.body.replaceChildren(root);
    const panel = new ChatPanel({
      renderMarkdown: () => {},
      linkify: () => {},
      toggleToolCall: () => undefined,
      openNote: () => {},
      renderTurnFeedback: () => {},
    });
    panel.mount(root);
    const events: SSEEvent[] = [];
    const delta: SSEEvent = { delta: '回答正文' };
    for (const name of order) {
      // The text delta streams after the tools settle, before the write pauses for approval.
      if (name === 'ark.pending_action') events.push(delta);
      events.push(parsedByName.get(name)!);
    }
    const { state, kinds } = drive(events, panel, initialChatState());

    // 3. planStreamAction gave the failover its own action — the whole point of the ticket.
    expect(kinds).toContain('failover');

    // 4. state observables, field by field, from the snapshot-built fixtures.
    const bubble = state.messages[0] as AssistantMessage;
    expect(bubble.failovers).toEqual([{
      failedModel: 'primary-model',
      nextModel: 'backup-model',
      category: 'upstream',
      detail: '上游 503',
      at: '2026-11-29T00:00:00Z',
    }]);
    expect(bubble.references).toEqual([{ path: '笔记/三体.md', title: '三体', section: '## 背景' }]);
    expect(bubble.content).toBe('回答正文');
    expect(bubble.toolCalls).toHaveLength(1);
    expect(bubble.toolCalls[0]!.result).toEqual({
      ok: false,
      state: 'failed',
      result: 'Error: no such note\nstack line',
      durationMs: 88,
    });
    expect(state.workingPlan).toEqual([{ title: '读主线笔记', status: 'in_progress', anchor: 'note.md 1-3 行' }]);
    expect(state.messages[1]).toEqual({ role: 'user', content: '先别发，改走归档流程' });
    expect(state.pendingAction).toEqual({
      action_id: 'action-e2e',
      tool: 'mcp__ark-core__write',
      arguments: { path: '收件箱/a.md' },
      summary: '写入 收件箱/a.md',
      state: 'pending',
    });
    expect(state.lastSnapshot).toMatchObject({ type: 'ark.snapshot', commit: 'abc123e' });
    expect(state.error).toEqual({ code: 'model', message: '模型调用失败：401', category: 'model' });

    // 5. DOM: the subtle trace notice and the trace the turn built.
    expect(root.querySelector('.ark-trace-failover')?.textContent).toBe(
      '容灾切换 · 原模型 primary-model → 备选 backup-model · 原因 上游 503 · 类别 upstream',
    );
    expect(root.querySelector('.ark-trace')?.classList.contains('ark-trace-open')).toBe(true);
    expect(root.querySelector('.ark-trace-summary')?.textContent).toBe(
      '运行轨迹 · 1 步 · 1 次工具 · 1 次失败 · 420ms · 150/30 tok',
    );
    const step = root.querySelector('.ark-trace-step')!;
    expect(step.querySelector('.ark-trace-step-label')?.textContent).toBe('检索');
    expect(step.getAttribute('data-status')).toBe('error');
    expect(root.querySelector('.ark-reference-chip')?.textContent).toBe('三体');
    expect(root.querySelector('.ark-message-content')?.textContent).toBe('回答正文');
  });

  it('a failover without next_model still renders 原模型/原因/类别', async () => {
    const payload = {
      ...buildPayload('ark.failover'),
      next_model: undefined,
    };
    delete (payload as Record<string, unknown>).next_model;
    const parsed = await parseFrames(`event: ark.failover\ndata: ${JSON.stringify(payload)}\n\n`);
    expect(parsed).toEqual([{
      type: 'ark.failover',
      failed_model: 'primary-model',
      category: 'upstream',
      detail: '上游 503',
      at: '2026-11-29T00:00:00Z',
    }]);

    const root = doc.createElement('div');
    doc.body.replaceChildren(root);
    const panel = new ChatPanel({
      renderMarkdown: () => {},
      linkify: () => {},
      toggleToolCall: () => undefined,
      openNote: () => {},
      renderTurnFeedback: () => {},
    });
    panel.mount(root);
    const { state } = drive(parsed, panel, initialChatState());

    const bubble = state.messages[0] as AssistantMessage;
    expect(bubble.failovers?.[0]?.nextModel).toBeNull();
    expect(root.querySelector('.ark-trace-failover')?.textContent).toBe(
      '容灾切换 · 原模型 primary-model · 原因 上游 503 · 类别 upstream',
    );
  });
});
