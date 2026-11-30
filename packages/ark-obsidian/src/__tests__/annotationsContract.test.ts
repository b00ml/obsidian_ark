/**
 * The frontend half of the annotation contract: what this shell sends and reads, checked
 * against the committed snapshot `packages/ark-agent/contract.schema.json`.
 *
 * Same gate as `contractGate.test.ts`, for the HTTP payloads: a backend field or enum renamed
 * without this side following fails here. The literal tables are this frontend's own claim; the
 * snapshot is the backend's, and neither is re-derived from the other.
 */

import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  ANNOTATION_FILTERS,
  ANNOTATION_SCOPES,
  ANNOTATION_STATUSES,
  ANNOTATION_TAGS,
  annotationQuery,
  toAnchorInput,
  toAnnotationView,
} from '../annotationsClient';

interface SchemaNode {
  enum?: string[];
  required?: string[];
  properties?: Record<string, SchemaNode>;
  items?: SchemaNode;
  anyOf?: SchemaNode[];
  $ref?: string;
  $defs?: Record<string, SchemaNode>;
  [key: string]: unknown;
}

interface ContractSnapshot {
  openapi: { paths: Record<string, unknown>; components: { schemas: Record<string, SchemaNode> } };
}

const SNAPSHOT_PATH = fileURLToPath(
  new URL('../../../ark-agent/contract.schema.json', import.meta.url),
);
const snapshot = JSON.parse(readFileSync(SNAPSHOT_PATH, 'utf8')) as ContractSnapshot;
const SCHEMAS = snapshot.openapi.components.schemas;

/** The fields this shell reads out of each payload. Spelling them out is the claim. */
export const ANNOTATION_ITEM_FIELDS = [
  'id', 'note_path', 'scope', 'tag', 'status', 'anchor', 'comment', 'created_at', 'updated_at',
];
/** Fields the server always sends, so the panel may read them without a fallback. */
const ITEM_REQUIRED = [
  'id', 'note_path', 'scope', 'tag', 'status', 'comment', 'created_at', 'updated_at',
];
const OPTIONAL_ITEM_FIELDS = ['agent_note', 'resolved_at', 'resolved_commit', 'line_range', 'drifted'];
const ANCHOR_FIELDS = ['exact', 'prefix', 'suffix', 'heading', 'line_hint', 'base_hash'];
const LIST_FIELDS = ['note_path', 'content_hash', 'annotations', 'open_counts'];
const LIST_REQUIRED = ['annotations', 'open_counts'];
const CREATE_FIELDS = ['path', 'scope', 'tag', 'anchor', 'comment'];

/** The management routes (ticket 02) and the fields this shell reads off each one. */
const UPDATE_FIELDS = ['path', 'comment', 'tag', 'status'];
const DELETE_REQUEST_FIELDS = ['path'];
const DELETE_RESPONSE_FIELDS = ['note_path', 'annotation_id', 'file_removed', 'open_remaining'];
const CLEAR_REQUEST_FIELDS = ['path'];
const CLEAR_RESPONSE_FIELDS = ['note_path', 'removed'];
const EXPORT_FIELDS = ['note_path', 'status', 'count', 'markdown'];

/** Resolve a `$ref` against the snapshot's `components.schemas` table. */
function deref(node: SchemaNode | undefined): SchemaNode | undefined {
  if (node?.$ref === undefined) return node;
  const name = node.$ref.split('/').pop();
  return name === undefined ? undefined : SCHEMAS[name];
}

describe('annotation contract gate: routes and payloads', () => {
  it('declares both annotation routes in the committed snapshot', () => {
    const paths = Object.keys(snapshot.openapi.paths);
    expect(paths).toContain('/v1/annotations');
    const operations = snapshot.openapi.paths['/v1/annotations'] as Record<string, unknown>;
    expect(Object.keys(operations).sort()).toEqual(['get', 'post']);
  });

  it('declares the host-rename migration route and the two paths it carries', () => {
    const operations = snapshot.openapi.paths['/v1/annotations/migrate'] as
      | Record<string, unknown>
      | undefined;
    expect(operations, 'the snapshot lost POST /v1/annotations/migrate').toBeDefined();
    expect(Object.keys(operations ?? {})).toEqual(['post']);

    const request = SCHEMAS['AnnotationMigrateRequest'];
    expect(Object.keys(request?.properties ?? {}).sort()).toEqual(['from_path', 'to_path']);
    expect([...(request?.required ?? [])].sort()).toEqual(['from_path', 'to_path']);

    const answer = SCHEMAS['AnnotationMigrateResponse'];
    expect(Object.keys(answer?.properties ?? {}).sort()).toEqual(['from_path', 'moved', 'to_path']);
    expect([...(answer?.required ?? [])].sort()).toEqual(['from_path', 'moved', 'to_path']);
  });

  it('keeps the list response fields this shell consumes', () => {
    const schema = SCHEMAS['AnnotationListResponse'];
    expect(schema, 'the snapshot lost AnnotationListResponse').toBeDefined();
    expect(Object.keys(schema?.properties ?? {}).sort()).toEqual([...LIST_FIELDS].sort());
    expect([...(schema?.required ?? [])].sort()).toEqual([...LIST_REQUIRED].sort());
    // The items are the same model the create route answers with.
    const items = deref(schema?.properties?.annotations?.items);
    expect(items).toBe(SCHEMAS['AnnotationItem']);
  });

  it('keeps the item fields the panel renders', () => {
    const schema = SCHEMAS['AnnotationItem'];
    expect(Object.keys(schema?.properties ?? {}).sort()).toEqual(
      [...ANNOTATION_ITEM_FIELDS, ...OPTIONAL_ITEM_FIELDS].sort(),
    );
    expect([...(schema?.required ?? [])].sort()).toEqual([...ITEM_REQUIRED].sort());
    const anchor = deref(schema?.properties?.anchor);
    const anchorShape = anchor?.anyOf?.map(deref).find((node) => node !== undefined && node.type === 'object');
    expect(Object.keys(anchorShape?.properties ?? {}).sort()).toEqual([...ANCHOR_FIELDS].sort());
  });

  it('keeps the create request fields this shell sends', () => {
    const schema = SCHEMAS['AnnotationCreateRequest'];
    expect(Object.keys(schema?.properties ?? {}).sort()).toEqual([...CREATE_FIELDS].sort());
    expect([...(schema?.required ?? [])].sort()).toEqual(['path']);
  });

  it('pins every enum vocabulary to the snapshot', () => {
    const enums: Array<[string, readonly string[]]> = [
      ['AnnotationScope', ANNOTATION_SCOPES],
      ['AnnotationTag', ANNOTATION_TAGS],
      ['AnnotationStatus', ANNOTATION_STATUSES],
    ];
    for (const [name, frontend] of enums) {
      const node = SCHEMAS[name];
      expect(node, `the snapshot lost ${name}`).toBeDefined();
      expect([...(node?.enum ?? [])].sort()).toEqual([...frontend].sort());
    }
    // The `all` filter is the query's third value, not a stored status: the server takes
    // three values on `status` and only two of them are statuses.
    expect([...ANNOTATION_FILTERS]).toEqual(['open', 'resolved', 'all']);
    // ...and that third value has its own enum in the contract, so the export route's `status`
    // is documented rather than left as a bare string.
    expect([...(SCHEMAS['AnnotationFilter']?.enum ?? [])].sort()).toEqual(
      [...ANNOTATION_FILTERS].sort(),
    );
  });

  it('declares the management routes with the methods the shell actually uses', () => {
    const paths = snapshot.openapi.paths;
    const item = paths['/v1/annotations/{annotation_id}'] as Record<string, unknown>;
    expect(Object.keys(item).sort()).toEqual(['delete', 'patch']);
    expect(Object.keys(paths['/v1/annotations/clear-resolved'] as object)).toEqual(['post']);
    expect(Object.keys(paths['/v1/annotations/export'] as object)).toEqual(['get']);
  });

  it('keeps the update request fields and the fact that none of them is required but the path', () => {
    const schema = SCHEMAS['AnnotationUpdateRequest'];
    expect(Object.keys(schema?.properties ?? {}).sort()).toEqual([...UPDATE_FIELDS].sort());
    // Every editable field is optional: a PATCH may carry only the status, so a stale row
    // cannot overwrite a comment someone else just changed.
    expect([...(schema?.required ?? [])].sort()).toEqual(['path']);
  });

  it('keeps the delete, prune and export payloads this shell reads', () => {
    const deleteRequest = SCHEMAS['AnnotationDeleteRequest'];
    expect(Object.keys(deleteRequest?.properties ?? {}).sort()).toEqual(DELETE_REQUEST_FIELDS);
    const deleteResponse = SCHEMAS['AnnotationDeleteResponse'];
    expect(Object.keys(deleteResponse?.properties ?? {}).sort()).toEqual(
      [...DELETE_RESPONSE_FIELDS].sort(),
    );
    expect([...(deleteResponse?.required ?? [])].sort()).toEqual([...DELETE_RESPONSE_FIELDS].sort());

    const clearRequest = SCHEMAS['AnnotationClearResolvedRequest'];
    expect(Object.keys(clearRequest?.properties ?? {}).sort()).toEqual(CLEAR_REQUEST_FIELDS);
    const clearResponse = SCHEMAS['AnnotationClearResolvedResponse'];
    expect(Object.keys(clearResponse?.properties ?? {}).sort()).toEqual(
      [...CLEAR_RESPONSE_FIELDS].sort(),
    );
    expect([...(clearResponse?.required ?? [])].sort()).toEqual([...CLEAR_RESPONSE_FIELDS].sort());

    const exported = SCHEMAS['AnnotationExportResponse'];
    expect(Object.keys(exported?.properties ?? {}).sort()).toEqual([...EXPORT_FIELDS].sort());
    expect([...(exported?.required ?? [])].sort()).toEqual([...EXPORT_FIELDS].sort());
    // `status` on the export is the shared filter enum, not an open-coded string.
    expect(deref(exported?.properties?.status)).toBe(SCHEMAS['AnnotationFilter']);
  });
});

describe('annotation anchor input', () => {
  it('round-trips a stored anchor into a create body', () => {
    expect(
      toAnchorInput({
        exact: '需要删减的句子。',
        prefix: 'p',
        suffix: 's',
        heading: '小节',
        line_hint: [7, 7],
        base_hash: 'abc',
      }),
    ).toEqual({
      exact: '需要删减的句子。',
      prefix: 'p',
      suffix: 's',
      heading: '小节',
      line_hint: [7, 7],
      base_hash: 'abc',
    });
    expect(toAnchorInput(null)).toBeNull();
  });

  it('refuses an anchor with no line hint rather than sending a body the server rejects', () => {
    expect(() =>
      toAnchorInput({ exact: '只剩原文。', heading: null }),
    ).toThrow('缺少行号锚点');
  });
});

describe('annotation list query', () => {
  it('names the note and the status filter, and omits what was not asked for', () => {
    expect(annotationQuery({ path: '笔记/长文.md', status: 'open' })).toBe(
      '?path=%E7%AC%94%E8%AE%B0%2F%E9%95%BF%E6%96%87.md&status=open',
    );
    expect(annotationQuery({})).toBe('');
    expect(annotationQuery({ status: 'all' })).toBe('?status=all');
  });

  it('normalizes an annotation without an Agent note or resolution into the panel view', () => {
    const view = toAnnotationView({
      id: 'a-1', note_path: 'n.md', scope: 'page', tag: 'idea', status: 'open',
      anchor: null, comment: '整页想法。', created_at: 'c', updated_at: 'u',
    });
    expect(view).toEqual({
      id: 'a-1', note_path: 'n.md', scope: 'page', tag: 'idea', status: 'open', anchor: null,
      comment: '整页想法。', created_at: 'c', updated_at: 'u', line_range: null, drifted: false,
    });
    // The optional fields are absent from the view, not rendered as `undefined`.
    expect('agent_note' in view).toBe(false);
    expect('resolved_at' in view).toBe(false);
  });
});
