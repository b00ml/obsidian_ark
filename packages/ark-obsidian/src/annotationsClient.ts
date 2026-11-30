/**
 * The `/v1/annotations` HTTP client, and the one place stored annotations are read into the
 * panel's view type.
 *
 * Annotations are a human concern with an HTTP-only surface (ADR 0005): they are not published
 * through `/mcp`, so the shell talks to `/v1/annotations` directly, exactly like sessions and
 * turn feedback do. Every field this module reads is typed here and pinned against the committed
 * contract snapshot by the frontend contract gate.
 */

import type { AnnotationView } from '../../ark-ui/src/index';

/** The three vocabularies the contract fixes; the gate compares each with the snapshot. */
export const ANNOTATION_SCOPES = ['selection', 'page'] as const;
export const ANNOTATION_TAGS = ['delete', 'rewrite', 'expand', 'verify', 'idea'] as const;
export const ANNOTATION_STATUSES = ['open', 'resolved'] as const;
export const ANNOTATION_FILTERS = ['open', 'resolved', 'all'] as const;

export type AnnotationScope = (typeof ANNOTATION_SCOPES)[number];
export type AnnotationTag = (typeof ANNOTATION_TAGS)[number];
export type AnnotationStatus = (typeof ANNOTATION_STATUSES)[number];
export type AnnotationFilter = (typeof ANNOTATION_FILTERS)[number];

/** The anchor an editor captured: the passage, 32 characters of context, and its section. */
export interface AnnotationAnchor {
  exact: string;
  prefix?: string;
  suffix?: string;
  heading?: string | null;
  line_hint: [number, number];
  base_hash?: string;
}

/** One stored annotation as the response carries it, before the panel's view mapping. */
export interface AnnotationRecord {
  id: string;
  note_path: string;
  scope: AnnotationScope;
  tag: AnnotationTag;
  status: AnnotationStatus;
  anchor: AnnotationAnchor | null;
  comment: string;
  created_at: string;
  updated_at: string;
  resolved_at?: string | null;
  resolved_commit?: string | null;
  agent_note?: string | null;
  line_range?: number[] | null;
  drifted?: boolean;
}

/** `GET /v1/annotations`: the filtered remarks plus the counts the tab badge needs. */
export interface AnnotationListPayload {
  note_path: string | null;
  content_hash: string | null;
  annotations: AnnotationRecord[];
  open_counts: Record<string, number>;
}

export interface AnnotationQuery {
  /** One note, or omitted for the whole vault. */
  path?: string;
  status?: AnnotationFilter;
}

function base(baseUrl: string): string {
  return baseUrl.trim().replace(/\/+$/, '');
}

function headers(token: string): Record<string, string> {
  return { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` };
}

/** The query string of a list request; omitted values stay omitted. */
export function annotationQuery(query: AnnotationQuery): string {
  const params = new URLSearchParams();
  if (query.path) params.set('path', query.path);
  if (query.status) params.set('status', query.status);
  const text = params.toString();
  return text ? `?${text}` : '';
}

/**
 * Read one note's annotations, or the vault's.
 *
 * A failure throws with the server's own words: the panel shows them instead of an empty list,
 * because "you have no annotations" and "the server refused" are different facts.
 */
export async function fetchAnnotations(
  baseUrl: string,
  token: string,
  query: AnnotationQuery = {},
): Promise<AnnotationListPayload> {
  const res = await fetch(`${base(baseUrl)}/v1/annotations${annotationQuery(query)}`, {
    headers: headers(token),
  });
  if (!res.ok) throw new Error(`${res.status}: ${await res.text()}`);
  const body = (await res.json()) as Partial<AnnotationListPayload>;
  return {
    note_path: body.note_path ?? null,
    content_hash: body.content_hash ?? null,
    annotations: body.annotations ?? [],
    open_counts: body.open_counts ?? {},
  };
}

/** The body of `POST /v1/annotations`: one review remark on one note. */
export interface CreateAnnotationInput {
  path: string;
  scope: AnnotationScope;
  tag: AnnotationTag;
  anchor?: AnnotationAnchor | null;
  comment?: string;
}

/** Store one annotation; the answer is the annotation as written. */
export async function createAnnotation(
  baseUrl: string,
  token: string,
  input: CreateAnnotationInput,
): Promise<AnnotationRecord> {
  const body: Record<string, unknown> = {
    path: input.path,
    scope: input.scope,
    tag: input.tag,
  };
  if (input.anchor !== undefined && input.anchor !== null) body.anchor = input.anchor;
  if (input.comment !== undefined) body.comment = input.comment;
  const res = await fetch(`${base(baseUrl)}/v1/annotations`, {
    method: 'POST',
    headers: headers(token),
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`${res.status}: ${await res.text()}`);
  return (await res.json()) as AnnotationRecord;
}

/**
 * The stored annotation as the shared panel renders it.
 *
 * `line_range` and `drifted` come from the server (it can see the note); this mapping only
 * normalizes what a payload may omit, so a panel row never has to know which fields are optional.
 */
export function toAnnotationView(record: AnnotationRecord): AnnotationView {
  const view: AnnotationView = {
    id: record.id,
    note_path: record.note_path,
    scope: record.scope,
    tag: record.tag,
    status: record.status,
    anchor: record.anchor,
    comment: record.comment,
    created_at: record.created_at,
    updated_at: record.updated_at,
    line_range: record.line_range ?? null,
    drifted: record.drifted === true,
  };
  if (record.agent_note !== undefined && record.agent_note !== null) {
    view.agent_note = record.agent_note;
  }
  if (record.resolved_at !== undefined && record.resolved_at !== null) {
    view.resolved_at = record.resolved_at;
  }
  return view;
}

/** The body of `POST /v1/annotations/migrate`: the host renamed a note, follow it. */
export interface MigrateAnnotationsInput {
  fromPath: string;
  toPath: string;
}

/** What the migrate route answers: the paths as sent, and how many remarks came along. */
export interface MigrateAnnotationsResult {
  from_path: string;
  to_path: string;
  moved: number;
}

/**
 * Carry a note's annotations to the path the host just renamed it to.
 *
 * Called from the `vault.on('rename')` hook, after Obsidian has already moved the file. It
 * creates no Git commit (ADR 0005): renaming a note is the user's own action, not an Ark
 * operation, so the vault's history stays exactly as long as it was.
 */
export async function migrateAnnotations(
  baseUrl: string,
  token: string,
  input: MigrateAnnotationsInput,
): Promise<MigrateAnnotationsResult> {
  const res = await fetch(`${base(baseUrl)}/v1/annotations/migrate`, {
    method: 'POST',
    headers: headers(token),
    body: JSON.stringify({ from_path: input.fromPath, to_path: input.toPath }),
  });
  if (!res.ok) throw new Error(`${res.status}: ${await res.text()}`);
  const body = (await res.json()) as Partial<MigrateAnnotationsResult>;
  return {
    from_path: body.from_path ?? input.fromPath,
    to_path: body.to_path ?? input.toPath,
    moved: body.moved ?? 0,
  };
}

/** The number a tab badge shows: how many remarks on this note still wait for a revision. */
export function openCount(counts: Record<string, number>, path: string | null): number {
  return path === null ? 0 : counts[path] ?? 0;
}
