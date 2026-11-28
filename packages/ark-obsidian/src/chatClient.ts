/**
 * SSE client for `/v1/chat/completions` endpoint.
 * Parses standard `data: {...}` lines and `event: ark.*` lines.
 */

import { parseTiers, type Tier } from './tiers';

export interface ChatMessage {
  role: 'user' | 'assistant' | 'system';
  content: string;
}

export interface ChatRequest {
  model: string;
  messages: ChatMessage[];
  stream: true;
  ark?: {
    session_id?: string;
    thread?: string;
    /** The workbench focus to burn after this one send: the active note and offered item cards. */
    workbench?: WorkbenchFocus;
    /** Which model tier serves this turn; the server falls back to chat when unconfigured. */
    tier?: Tier;
  };
}

/** The note the user is looking at, as plain text fields; any field may be omitted. */
export interface WorkbenchActiveNote {
  path: string;
  visible_range?: [number, number];
  selection?: string;
  open_annotations_count?: number;
}

/** One item card a plugin view offered to the chat composer (`ViewContext.attachToChat`). */
export interface ChatAttachment {
  kind: string;
  id?: string;
  path?: string;
  title?: string;
  snippet?: string;
}

export interface WorkbenchFocus {
  active_note?: WorkbenchActiveNote;
  attachments?: ChatAttachment[];
}

/** A note the turn's read-only tools touched; the server dedupes by path. */
export interface NoteReference {
  path: string;
  title?: string;
  section?: string;
}

/**
 * The enum vocabularies the committed contract snapshot fixes
 * (`packages/ark-agent/contract.schema.json`, the single source ticket 01 established).
 * Each array is the single source of both its runtime values and the TypeScript union
 * derived from it, and the contract gate test (`contractGate.test.ts`) compares every one
 * against the snapshot — so a backend rename or enum addition fails the gate before it
 * reaches the panel.
 */

/** How a tool call ended (`ark.tool_result.state`). */
export const TOOL_RESULT_STATES = ['ok', 'failed', 'not_run', 'indeterminate'] as const;
export type ToolResultState = (typeof TOOL_RESULT_STATES)[number];

/** Which layer an `ark.error` came from (`ark.error.category`). */
export const ERROR_CATEGORIES = ['server', 'model', 'tool'] as const;
export type ArkErrorCategory = (typeof ERROR_CATEGORIES)[number];

/** Why one failover candidate was skipped (`ark.failover.category`): probe verdicts plus `empty`. */
export const FAILOVER_CATEGORIES = [
  'ok', 'auth', 'not_found', 'network', 'rate_limit', 'timeout', 'upstream', 'config', 'empty',
] as const;
export type FailoverCategory = (typeof FAILOVER_CATEGORIES)[number];

/** One working-plan step's state (`ark.plan.steps[].status`). */
export const PLAN_STEP_STATUSES = ['pending', 'in_progress', 'done', 'skipped'] as const;
export type PlanStepStatus = (typeof PLAN_STEP_STATUSES)[number];

/** What a `/v1/models/check` probe names as its verdict (`ModelCheckResponse.category`). */
export const PROBE_CATEGORIES = [
  'ok', 'auth', 'not_found', 'network', 'rate_limit', 'timeout', 'upstream', 'config',
] as const;
export type ProbeCategory = (typeof PROBE_CATEGORIES)[number];

export interface ArkSessionEvent {
  type: 'ark.session';
  session_id: string;
  thread: string | null;
  /**
   * This request's turn, announced before any text of the turn exists so the reply
   * bubble can bind to it. Also on the terminal events.
   */
  turn_id?: string;
}

export interface ArkToolCallEvent {
  type: 'ark.tool_call';
  call_id: string;
  tool: string;
  /**
   * The parsed arguments object the server sends — the same shape `ark.pending_action`
   * carries, not a JSON string. Typed `unknown` so every reader renders it deliberately:
   * declaring it `string` is what made the live trace throw `raw.trim is not a function`
   * while the string-shaped fixtures stayed green.
   */
  arguments: unknown;
}

export interface ArkToolResultEvent {
  type: 'ark.tool_result';
  call_id: string;
  ok: boolean;
  /**
   * How the call ended: `ok` and `failed` are proved, `not_run` means it never ran, and
   * `indeterminate` means it ran but nobody knows whether it took effect.
   */
  state?: ToolResultState;
  result: string;
  /** How long the tool ran; the server reports it once it knows. */
  duration_ms?: number;
}

export interface ArkPendingActionEvent {
  type: 'ark.pending_action';
  action_id: string;
  tool: string;
  /** The turn this paused call belongs to, so the resumed stream can still be bound. */
  turn_id?: string;
  /** A JSON object, the same shape `ark.tool_call` carries - not a pre-rendered string. */
  arguments?: unknown;
  /** One sentence describing what the call will do, when the server sends one. */
  summary?: string;
}

/** A user interjection the turn merged into its conversation between two tool batches. */
export interface ArkSteerEvent {
  type: 'ark.steer';
  message: string;
  /** The turn that consumed the interjection, when the server reports it. */
  turn_id?: string;
}

export interface ArkSnapshotEvent {
  type: 'ark.snapshot';
  /** Which model step this snapshot closes; absent on the turn's final snapshot. */
  step?: number;
  session_id?: string;
  /** The turn this snapshot belongs to; every snapshot of a turn carries it. */
  turn_id?: string;
  /** How long that step's model call took. */
  duration_ms?: number;
  /** Tokens that step spent. */
  usage?: { prompt: number; completion: number };
  /** The whole turn's spend, on the final snapshot. */
  totals?: { input: number; output: number };
  /** The snapshot to undo; null when the turn wrote nothing (the server sends null). */
  commit: string | null;
  files: number;
}

export interface ArkErrorEvent {
  type: 'ark.error';
  /**
   * The unified contract shape (`contracts.py`, snapshot `ark.error`): `code` + `message`
   * required, `category` / `turn_id` riding along when they mean anything. Every failure
   * on the stream — turn business errors (budget / model / unknown write) and the
   * top-level catch-all alike — speaks this one shape. The legacy heterogeneous
   * `{error, category}` payload is no longer on the wire, but a legacy or external sender
   * may still produce it, so the reading layer (`applyEvent`) keeps a defensive fallback
   * to `error`: it never throws, whatever fields are missing.
   */
  code: string;
  message: string;
  category?: ArkErrorCategory | null;
  turn_id?: string | null;
  /** Legacy/external payloads only; not part of the contract. Read defensively. */
  error?: string;
}

/**
 * One pre-first-delta switch to the next candidate in `[primary, *fallbacks]`
 * (`ark.failover`). The fields are exactly what the failover chain records — the model
 * whose call failed, why (`category`), the redacted `detail`, the candidate taking over
 * (`next_model`) and the UTC instant (`at`) — not the idealized
 * `{from_model, to_model, reason, attempt}` shape that never was on the wire.
 */
export interface ArkFailoverEvent {
  type: 'ark.failover';
  /** The model whose call failed before the first token reached the stream. */
  failed_model: string;
  /** Why the candidate was skipped: a probe verdict, plus `empty` for a stream that ended saying nothing. */
  category: FailoverCategory;
  /** The redacted failure detail, safe to show. */
  detail: string;
  /** The candidate taking over; absent or null when no candidate remained. */
  next_model?: string | null;
  /** The UTC instant of the switch. */
  at: string;
}

/**
 * Notes the turn's read-only tools have settled on, pushed as soon as they are known - before
 * any body chunk. Each event carries only the paths not sent before; the panel dedupes again
 * and renders one clickable chip per note above the streaming bubble's body.
 */
export interface ArkReferencesEvent {
  type: 'ark.references';
  references: NoteReference[];
}

/** One step of the working plan the model maintains with `ark_plan` during a turn. */
export interface PlanStep {
  title: string;
  status: PlanStepStatus;
  /** Where the evidence lives, e.g. a note path with a line range. */
  anchor?: string;
}

export interface ArkPlanEvent {
  type: 'ark.plan';
  /** The whole checklist after this update; an empty list means the plan was cleared. */
  steps: PlanStep[];
}

export interface StreamChunk {
  delta: string;
}

export type SSEEvent =
  | ArkSessionEvent
  | ArkToolCallEvent
  | ArkToolResultEvent
  | ArkPendingActionEvent
  | ArkSteerEvent
  | ArkSnapshotEvent
  | ArkErrorEvent
  | ArkReferencesEvent
  | ArkPlanEvent
  | ArkFailoverEvent
  | StreamChunk;

/**
 * Every `ark.*` event type this client registers and parses, in `SSEEvent` order.
 *
 * The contract gate test (`contractGate.test.ts`) compares this list against the committed
 * snapshot's `sse_events` — exactly these ten, no more, no less — so a backend event rename
 * or addition fails the gate before anything on the wire goes unparsed by the panel.
 */
export const ARK_EVENT_TYPES = [
  'ark.session',
  'ark.tool_call',
  'ark.tool_result',
  'ark.pending_action',
  'ark.steer',
  'ark.snapshot',
  'ark.error',
  'ark.references',
  'ark.plan',
  'ark.failover',
] as const;

interface ParsedLine {
  eventType: string | null;
  data: string | null;
}

/**
 * Parse an SSE text stream and yield events.
 * Handles cross-chunk line splits.
 */
export async function* parseSSE(stream: ReadableStream<Uint8Array>): AsyncIterable<SSEEvent> {
  const decoder = new TextDecoder();
  const reader = stream.getReader();
  let buffer = '';
  let currentEvent: string | null = null;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        const parsed = parseLine(line);
        if (parsed.eventType !== null) {
          currentEvent = parsed.eventType;
        }
        if (parsed.data !== null) {
          const event = buildEvent(currentEvent || '', parsed.data);
          if (event) yield event;
          currentEvent = null;
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}

function parseLine(line: string): ParsedLine {
  if (line.startsWith('event: ')) {
    return { eventType: line.slice(7).trim(), data: null };
  }
  if (line.startsWith('data: ')) {
    return { eventType: null, data: line.slice(6) };
  }
  return { eventType: null, data: null };
}

function buildEvent(eventType: string, data: string): SSEEvent | null {
  if (data === '[DONE]') return null;

  if (eventType.startsWith('ark.')) {
    try {
      const parsed = JSON.parse(data);
      return { type: eventType, ...parsed } as SSEEvent;
    } catch {
      return null;
    }
  }

  // Standard OpenAI chunk: data: {"choices":[{"delta":{"content":"text"}}]}
  try {
    const chunk = JSON.parse(data);
    const delta = chunk.choices?.[0]?.delta?.content;
    if (typeof delta === 'string') {
      return { delta };
    }
  } catch {}

  return null;
}

/**
 * What to tell the user when a chat request is refused.
 *
 * The server's failures are English JSON details; the panel should say what to fix instead.
 */
export function chatFailureMessage(status: number, body: string): string {
  if (status === 404 && body.includes('No chat model configured')) {
    return '未配置对话模型：在 ark.toml 的 [model] 里填 chat，然后重启 ark serve';
  }
  if (status === 403 && body.includes('No agent budget')) {
    return '未配置 agent 预算：在 ark.toml 里加 [budget.agent]，否则 agent 不会调用模型';
  }
  if (status === 401) {
    return 'token 被拒绝：核对设置里的 token 与 vault 的 .env 里的 ARK_TOKEN';
  }
  return `${status}: ${body}`;
}

/**
 * Send a chat request and return the SSE stream.
 */
export async function sendChatRequest(
  baseUrl: string,
  token: string,
  request: ChatRequest,
  signal?: AbortSignal
): Promise<ReadableStream<Uint8Array>> {
  const url = `${baseUrl}/v1/chat/completions`;
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(request),
    signal,
  });

  if (!res.ok) {
    const text = await res.text();
    throw new Error(chatFailureMessage(res.status, text));
  }

  if (!res.body) {
    throw new Error('No response body');
  }

  return res.body;
}

/**
 * Send an action decision (approve/reject), with the user's optional note.
 *
 * The note rides with the decision: on reject it is the reason the model reads, on approve it is
 * appended to the tool's receipt. A blank note is omitted, so the request is exactly what it
 * always was when the user typed nothing.
 */
export async function sendActionDecision(
  baseUrl: string,
  token: string,
  actionId: string,
  decision: 'approve' | 'reject',
  reason?: string
): Promise<ReadableStream<Uint8Array>> {
  const url = `${baseUrl}/v1/actions/${actionId}`;
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({ decision, ...(reason ? { reason } : {}) }),
  });

  if (!res.ok) {
    const text = await res.text();
    throw new Error(`${res.status}: ${text}`);
  }

  if (!res.body) {
    throw new Error('No response body');
  }

  return res.body;
}

/**
 * Send a mid-turn interjection (`steer`) to a session's active turn.
 *
 * The turn picks it up when the current tool batch settles; the stream is never cut. A 409 means
 * there is nothing to steer - no such session, or its turn has already closed.
 */
export async function sendSteer(
  baseUrl: string,
  token: string,
  sessionId: string,
  message: string
): Promise<{ status: string; position: number }> {
  const url = `${baseUrl}/v1/sessions/${sessionId}/steer`;
  const res = await fetch(url, {
    method: 'POST',
    headers: authHeaders(token),
    body: JSON.stringify({ message }),
  });

  if (!res.ok) {
    const text = await res.text();
    throw new Error(`${res.status}: ${text}`);
  }

  return res.json();
}

/**
 * End a session and save checkpoint.
 */
export async function endSession(
  baseUrl: string,
  token: string,
  sessionId: string
): Promise<{ status: string; excerpt?: string; reason?: string }> {
  const url = `${baseUrl}/v1/sessions/${sessionId}/end`;
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
    },
  });

  if (res.status === 404) {
    // The session exists on disk but not in the server's memory (never opened in this process, or
    // already ended). There is nothing to checkpoint and nothing for the user to fix.
    return { status: 'skipped', reason: 'session not found' };
  }

  if (!res.ok) {
    const text = await res.text();
    throw new Error(`${res.status}: ${text}`);
  }

  return res.json();
}

/** A row in the session list: enough to pick one, without its turns. */
export interface SessionSummary {
  session_id: string;
  title: string;
  updated_at: string;
  turns: number;
  tokens: number;
}

/** One turn as the server saved it. Tool results are not stored — the trace has those. */
export interface SessionTurn {
  turn_id?: string;
  at?: string;
  user?: string;
  assistant?: string;
  tools?: { tool: string; ok: boolean }[];
  commit?: string | null;
  error?: string | null;
}

/** A whole conversation, so a panel can render it again. */
export interface SessionRecord {
  session_id: string;
  title: string;
  created_at?: string;
  updated_at?: string;
  turns: SessionTurn[];
}

function authHeaders(token: string): Record<string, string> {
  return { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` };
}

/** Recent conversations in this vault, newest first. */
export async function listSessions(
  baseUrl: string,
  token: string,
  limit = 20
): Promise<SessionSummary[]> {
  const res = await fetch(`${baseUrl}/v1/sessions?limit=${limit}`, {
    headers: authHeaders(token),
  });
  if (!res.ok) {
    throw new Error(`${res.status}: ${await res.text()}`);
  }
  const body = (await res.json()) as { data?: SessionSummary[] };
  return body.data ?? [];
}

/** One conversation, whole. */
export async function loadSession(
  baseUrl: string,
  token: string,
  sessionId: string
): Promise<SessionRecord> {
  const res = await fetch(`${baseUrl}/v1/sessions/${sessionId}`, {
    headers: authHeaders(token),
  });
  if (!res.ok) {
    throw new Error(`${res.status}: ${await res.text()}`);
  }
  return res.json();
}

/** Rename a conversation; later turns will not overwrite the name. */
export async function renameSession(
  baseUrl: string,
  token: string,
  sessionId: string,
  title: string
): Promise<string> {
  const res = await fetch(`${baseUrl}/v1/sessions/${sessionId}`, {
    method: 'PATCH',
    headers: authHeaders(token),
    body: JSON.stringify({ title }),
  });
  if (!res.ok) {
    throw new Error(`${res.status}: ${await res.text()}`);
  }
  const body = (await res.json()) as { title?: string };
  return body.title ?? title;
}

/** Forget a conversation. Its traces stay. */
export async function deleteSession(
  baseUrl: string,
  token: string,
  sessionId: string
): Promise<void> {
  const res = await fetch(`${baseUrl}/v1/sessions/${sessionId}`, {
    method: 'DELETE',
    headers: authHeaders(token),
  });
  if (!res.ok && res.status !== 204) {
    throw new Error(`${res.status}: ${await res.text()}`);
  }
}

/** What the server looks like from here: up, up-but-refusing-us, or not there at all. */
export type ConnectionState = 'ok' | 'unauthorized' | 'unreachable';

/**
 * Ask ark serve whether it is alive and whether it accepts this token.
 *
 * A separate probe from the chat stream on purpose: the panel has to say "未连接" while the
 * user is still typing, and a chat request is far too expensive to poll.
 */
export async function probeConnection(
  baseUrl: string,
  token: string,
  timeoutMs = 4000
): Promise<ConnectionState> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${baseUrl.trim().replace(/\/+$/, '')}/v1/models`, {
      headers: authHeaders(token),
      signal: controller.signal,
    });
    if (res.ok) return 'ok';
    if (res.status === 401 || res.status === 403) return 'unauthorized';
    return 'unreachable';
  } catch {
    return 'unreachable';
  } finally {
    clearTimeout(timer);
  }
}

/** One rating the user left on a finished chat turn. */
export interface TurnFeedbackRecord {
  turn_id: string;
  rating: 'up' | 'down';
  /** The complaint class the user picked, when they picked one. */
  category?: string | null;
  /** The user's own words, when they wrote any. */
  reason?: string | null;
  session_id?: string | null;
  recorded_at: string;
  /** The turn's trace file, vault-relative, or null when none exists. */
  trace_path?: string | null;
}

export interface TurnFeedbackInput {
  rating: 'up' | 'down';
  category?: string;
  reason?: string;
  session_id?: string;
}

/**
 * Rate a finished turn.
 *
 * The record lands in the vault's local `.ark/turn-feedback.jsonl` sidecar - never in the
 * vault Git worktree and never in Core's long-term-memory log `ark/feedback.jsonl`.
 */
export async function sendTurnFeedback(
  baseUrl: string,
  token: string,
  turnId: string,
  input: TurnFeedbackInput
): Promise<TurnFeedbackRecord> {
  const res = await fetch(`${baseUrl}/v1/turns/${encodeURIComponent(turnId)}/feedback`, {
    method: 'POST',
    headers: authHeaders(token),
    body: JSON.stringify(input),
  });
  if (!res.ok) {
    throw new Error(`${res.status}: ${await res.text()}`);
  }
  return res.json();
}

/** Recent turn feedback, newest first; `rating` filters, `limit` caps. */
export async function listTurnFeedback(
  baseUrl: string,
  token: string,
  options: { limit?: number; rating?: 'up' | 'down' } = {}
): Promise<TurnFeedbackRecord[]> {
  const params = new URLSearchParams();
  if (options.limit !== undefined) params.set('limit', String(options.limit));
  if (options.rating !== undefined) params.set('rating', options.rating);
  const query = params.toString();
  const res = await fetch(`${baseUrl}/v1/turns/feedback${query ? `?${query}` : ''}`, {
    headers: authHeaders(token),
  });
  if (!res.ok) {
    throw new Error(`${res.status}: ${await res.text()}`);
  }
  const body = (await res.json()) as { data?: TurnFeedbackRecord[] };
  return body.data ?? [];
}

/**
 * The tiers the server can serve, for the panel's selector.
 *
 * Any failure is the default pair, never an error: a selector that cannot load must not
 * block the chat.
 */
export async function fetchModelTiers(baseUrl: string, token: string): Promise<Tier[]> {
  try {
    const res = await fetch(`${baseUrl.trim().replace(/\/+$/, '')}/v1/models`, {
      headers: authHeaders(token),
    });
    if (!res.ok) return parseTiers({});
    return parseTiers(await res.json());
  } catch {
    return parseTiers({});
  }
}

