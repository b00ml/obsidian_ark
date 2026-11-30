/**
 * The frontend↔backend schema contract gate (ticket 04 / spec 3a).
 *
 * Reads the COMMITTED authoritative snapshot `packages/ark-agent/contract.schema.json`
 * (exported byte-exact by `ark_agent.contract_snapshot`, ticket 01) and asserts that what
 * this frontend knows and parses matches it exactly: the ten `ark.*` event types, the
 * required fields the readers consume, and every enum vocabulary. Nothing here re-exports
 * or re-derives the snapshot — the file on disk is the only backend side of the gate, so a
 * backend field/enum/event rename fails this suite before it fails a user.
 *
 * The literal tables below (`REQUIRED_FIELDS`, the enum lists) are the frontend's own
 * claim, held next to the snapshot's: either side drifting breaks an assertion. That the
 * readers really do consume every required field is proven behaviourally in
 * `contractFlow.test.ts`, which builds fixtures from the snapshot's own field lists.
 */

import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  ARK_EVENT_TYPES,
  ERROR_CATEGORIES,
  FAILOVER_CATEGORIES,
  PLAN_STEP_STATUSES,
  PROBE_CATEGORIES,
  TOOL_RESULT_STATES,
} from '../chatClient';
import { INLINE_REWRITE_ACTIONS } from '../inlineRewrite';
import { ALL_TIERS } from '../tiers';

/** One JSON Schema node, as far as the gate needs to see into it. */
interface SchemaNode {
  enum?: string[];
  required?: string[];
  properties?: Record<string, SchemaNode>;
  $defs?: Record<string, SchemaNode>;
  [key: string]: unknown;
}

interface ContractSnapshot {
  openapi: { components: { schemas: Record<string, SchemaNode> } };
  sse_events: Record<string, SchemaNode>;
}

const SNAPSHOT_PATH = fileURLToPath(
  new URL('../../../ark-agent/contract.schema.json', import.meta.url),
);
const snapshot = JSON.parse(readFileSync(SNAPSHOT_PATH, 'utf8')) as ContractSnapshot;

/** The fields each event's frontend reader consumes, spelled out as literals. */
const REQUIRED_FIELDS: Record<string, string[]> = {
  'ark.error': ['code', 'message'],
  'ark.failover': ['failed_model', 'category', 'detail', 'at'],
  'ark.pending_action': ['action_id', 'tool'],
  'ark.plan': ['steps'],
  'ark.references': ['references'],
  'ark.session': ['session_id', 'turn_id'],
  'ark.snapshot': [],
  'ark.steer': ['message'],
  'ark.tool_call': ['call_id', 'tool', 'arguments'],
  'ark.tool_result': ['tool', 'call_id', 'ok', 'result'],
};

/** Enum vocabulary nodes in the snapshot, each pinned to the frontend's runtime list. */
const SNAPSHOT_ENUMS: { path: string[]; frontend: readonly string[] }[] = [
  { path: ['openapi', 'components', 'schemas', 'ModelTier'], frontend: ALL_TIERS },
  { path: ['openapi', 'components', 'schemas', 'ProbeCategory'], frontend: PROBE_CATEGORIES },
  { path: ['sse_events', 'ark.error', '$defs', 'ErrorCategory'], frontend: ERROR_CATEGORIES },
  { path: ['sse_events', 'ark.failover', '$defs', 'FailoverCategory'], frontend: FAILOVER_CATEGORIES },
  { path: ['sse_events', 'ark.plan', '$defs', 'PlanStepStatus'], frontend: PLAN_STEP_STATUSES },
  { path: ['sse_events', 'ark.tool_result', '$defs', 'ToolState'], frontend: TOOL_RESULT_STATES },
];

describe('contract gate: event types', () => {
  it('registers exactly the snapshot’s ark.* event types — no more, no less', () => {
    const snapshotEvents = Object.keys(snapshot.sse_events).sort();
    expect(snapshotEvents).toEqual([...ARK_EVENT_TYPES].sort());
  });

  it('the snapshot still declares all ten events, so the gate cannot pass on an empty file', () => {
    expect(Object.keys(snapshot.sse_events).sort()).toEqual([
      'ark.error',
      'ark.failover',
      'ark.pending_action',
      'ark.plan',
      'ark.references',
      'ark.session',
      'ark.snapshot',
      'ark.steer',
      'ark.tool_call',
      'ark.tool_result',
    ]);
  });
});

describe('contract gate: required fields', () => {
  it('declares exactly the required fields the frontend readers rely on', () => {
    for (const [name, required] of Object.entries(REQUIRED_FIELDS)) {
      const schema = snapshot.sse_events[name];
      expect(schema, `the snapshot lost the ${name} event`).toBeDefined();
      expect(
        [...(schema?.required ?? [])].sort(),
        `${name} required fields`,
      ).toEqual([...required].sort());
    }
  });

  it('keeps ark.error in the unified canonical shape {code, message, category?, turn_id?}', () => {
    const properties = Object.keys(snapshot.sse_events['ark.error']?.properties ?? {}).sort();
    expect(properties).toEqual(['category', 'code', 'message', 'turn_id']);
    // The legacy heterogeneous {error, category} payload is not part of the contract.
    expect(properties).not.toContain('error');
  });

  it('keeps ark.failover in the shape the failover chain actually emits', () => {
    const properties = Object.keys(snapshot.sse_events['ark.failover']?.properties ?? {}).sort();
    // failed_model/category/detail/at on the wire — not the idealized
    // {from_model, to_model, reason, attempt} shape that never was emitted.
    expect(properties).toEqual(['at', 'category', 'detail', 'failed_model', 'next_model']);
  });
});

describe('contract gate: enum vocabularies', () => {
  it('the frontend vocabulary keeps the contract’s values literally', () => {
    // Tool terminal states (`ark.tool_result.state`).
    expect([...TOOL_RESULT_STATES]).toEqual(['ok', 'failed', 'not_run', 'indeterminate']);
    // Model tiers a chat request may name (the tier selector's order is the frontend's own).
    expect([...ALL_TIERS]).toEqual(['auto', 'chat', 'fast', 'deep']);
    // Working-plan step statuses (`ark.plan.steps[].status`).
    expect([...PLAN_STEP_STATUSES]).toEqual(['pending', 'in_progress', 'done', 'skipped']);
    // Probe verdicts (`/v1/models/check` → ModelCheckResponse.category): exactly eight.
    expect(PROBE_CATEGORIES).toHaveLength(8);
    expect([...PROBE_CATEGORIES]).toEqual([
      'ok', 'auth', 'not_found', 'network', 'rate_limit', 'timeout', 'upstream', 'config',
    ]);
    // Which layer an ark.error came from.
    expect([...ERROR_CATEGORIES]).toEqual(['server', 'model', 'tool']);
    // Why a failover candidate was skipped: probe verdicts plus `empty`.
    expect([...FAILOVER_CATEGORIES]).toEqual([
      'ok', 'auth', 'not_found', 'network', 'rate_limit', 'timeout', 'upstream', 'config', 'empty',
    ]);
    // The 微伴写 rewrite actions (`POST /v1/creation/inline` → InlineRewriteRequest.action).
    expect([...INLINE_REWRITE_ACTIONS]).toEqual(['concise', 'polish', 'expand', 'custom']);
  });

  it('matches every enum node in the snapshot against the frontend’s vocabulary', () => {
    for (const { path, frontend } of SNAPSHOT_ENUMS) {
      let node: SchemaNode | undefined = snapshot as unknown as SchemaNode;
      for (const key of path) {
        node = node?.[key] as SchemaNode | undefined;
        expect(node, `the snapshot is missing ${path.join('.')}`).toBeDefined();
      }
      expect([...(node?.enum ?? [])].sort(), path.join('.')).toEqual([...frontend].sort());
    }
  });
});

describe('contract gate: /v1/creation/inline (微伴写)', () => {
  /** The two nodes that make up the rewrite route's wire, as the snapshot declares them. */
  function inlineNodes(): { request: SchemaNode; response: SchemaNode; usage: SchemaNode; action: SchemaNode } {
    const schemas = snapshot.openapi.components.schemas;
    const request = schemas.InlineRewriteRequest;
    const response = schemas.InlineRewriteResponse;
    const usage = schemas.InlineRewriteUsage;
    const action = schemas.InlineRewriteAction;
    expect(request, 'the snapshot lost InlineRewriteRequest').toBeDefined();
    expect(response, 'the snapshot lost InlineRewriteResponse').toBeDefined();
    expect(usage, 'the snapshot lost InlineRewriteUsage').toBeDefined();
    expect(action, 'the snapshot lost InlineRewriteAction').toBeDefined();
    return { request: request!, response: response!, usage: usage!, action: action! };
  }

  it('the action enum is exactly the vocabulary the dialog can send', () => {
    expect([...inlineNodes().action.enum!].sort()).toEqual([...INLINE_REWRITE_ACTIONS].sort());
  });

  it('the response always carries the text and the serving model the dialog renders', () => {
    const { response } = inlineNodes();
    expect([...(response.required ?? [])].sort()).toEqual(['model', 'rewritten']);
    // Every field the frontend reads is declared: `fallback_from` and `usage` are optional on
    // the wire, so the reader must tolerate their absence (proven in inlineRewrite.test.ts).
    expect(Object.keys(response.properties ?? {}).sort()).toEqual([
      'fallback_from',
      'model',
      'rewritten',
      'usage',
    ]);
    const usage = inlineNodes().usage;
    expect(Object.keys(usage.properties ?? {}).sort()).toEqual(['completion', 'prompt', 'total']);
  });

  it('the request declares the passage and action as required, everything else optional', () => {
    const { request } = inlineNodes();
    expect([...(request.required ?? [])].sort()).toEqual(['action', 'text']);
    expect(Object.keys(request.properties ?? {}).sort()).toEqual([
      'action',
      'context_after',
      'context_before',
      'instruction',
      'note_path',
      'text',
    ]);
  });

  it('a fallback tier names one of the tiers the contract knows', () => {
    const { response } = inlineNodes();
    // `fallback_from` is `ModelTier | null`; a `$ref` to ModelTier keeps both sides agreed on
    // the same four names, so the frontend can drop an unknown value instead of printing it.
    const fallback = response.properties!.fallback_from as SchemaNode & {
      anyOf?: SchemaNode[];
      $ref?: string;
    };
    const ref = fallback.$ref ?? (fallback.anyOf ?? []).find((branch) => branch.$ref)?.$ref;
    expect(ref, 'fallback_from must reference ModelTier').toBe('#/components/schemas/ModelTier');
    expect([...snapshot.openapi.components.schemas.ModelTier.enum!].sort()).toEqual(
      [...ALL_TIERS].sort(),
    );
  });
});
