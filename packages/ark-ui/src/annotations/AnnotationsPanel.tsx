/**
 * AnnotationsPanel — one note's review remarks, or the vault's, as a flat list.
 *
 * Design constraints this file obeys (root `DESIGN.md`):
 *  - no nested cards: a row is grouping by alignment and whitespace, never by another border;
 *  - secondary actions (`定位`/`解决`/`删除`) start hidden and appear on hover or focus-within,
 *    with `pointer-events: none` while hidden so an invisible button cannot eat a click;
 *  - every control is a native `<button>`, and status colours come from the shared
 *    `StatusBadge` tones rather than ad-hoc colours.
 *
 * The panel is host-agnostic on purpose: it receives already-fetched annotations and reports
 * intents back. Transport (HTTP), anchoring decisions and undo live in the shell.
 */

import type { ComponentChildren, JSX } from 'preact';
import { EmptyState } from '../components/EmptyState';
import { StatusBadge } from '../components/StatusBadge';

/** The five intents a review remark may carry, mapped to their label and status tone. */
export const ANNOTATION_TAGS = ['delete', 'rewrite', 'expand', 'verify', 'idea'] as const;
export type AnnotationTag = (typeof ANNOTATION_TAGS)[number];

const TAG_LABELS: Record<AnnotationTag, string> = {
  delete: '删减',
  rewrite: '改文案',
  expand: '补充',
  verify: '查证',
  idea: '想法',
};

/** Intent is a category, not a status: only `查证` (needs verification) wears a status tone. */
const TAG_TONES: Record<AnnotationTag, 'neutral' | 'warning'> = {
  delete: 'neutral',
  rewrite: 'neutral',
  expand: 'neutral',
  verify: 'warning',
  idea: 'neutral',
};

export interface AnnotationAnchorView {
  exact: string;
  prefix?: string;
  suffix?: string;
  heading?: string | null;
  line_hint?: [number, number] | number[];
  base_hash?: string;
}

/**
 * One annotation as the panel renders it: the stored fields plus the two facts a host
 * computes against the note as it is now (`line_range`, `drifted`).
 */
export interface AnnotationView {
  id: string;
  note_path: string;
  scope: 'selection' | 'page';
  tag: AnnotationTag;
  status: 'open' | 'resolved';
  anchor: AnnotationAnchorView | null;
  comment: string;
  created_at: string;
  updated_at: string;
  resolved_at?: string | null;
  agent_note?: string | null;
  /** The 1-based inclusive lines the passage occupies now; null for a page remark. */
  line_range?: number[] | null;
  /** True when the passage is gone and the range fell back to its section. */
  drifted?: boolean;
}

export type AnnotationListScope = 'page' | 'all';

export interface AnnotationsPanelProps {
  annotations: readonly AnnotationView[];
  /** `page` = the current note only, `all` = every note; a vault-wide list names each path. */
  scope?: AnnotationListScope;
  /** The note the panel follows; an empty list plus this path is a real empty state. */
  activeNotePath?: string | null;
  onAddPage: () => void;
  onLocate?: (annotation: AnnotationView) => void;
  onToggleStatus?: (annotation: AnnotationView) => void;
  onDelete?: (annotation: AnnotationView) => void;
  /** The empty state's one way out, e.g.「+ 整页」. Required — no dead-end empty page. */
  onEmptyAction: () => void;
  emptyTitle?: string;
  emptyActionLabel?: string;
  /** Host actions at the top right (`复制`, `清理已解决`, …), rendered in the shared bar. */
  actions?: ComponentChildren;
}

function tagLabel(tag: AnnotationTag): string {
  return TAG_LABELS[tag] ?? tag;
}

/** The heading breadcrumb of a selection anchor; a page remark has none. */
function headingOf(annotation: AnnotationView): string | null {
  const heading = annotation.anchor?.heading;
  return typeof heading === 'string' && heading.trim() !== '' ? heading.trim() : null;
}

/**
 * What `定位` should do, in the one place both the tooltip and the host read it.
 *
 * A drifted remark's range is the server's fallback — its section's heading, or the top of the
 * document — so the target is a place to read from, never the sentence to select. A live one
 * targets exactly the passage. A page remark targets nothing at all.
 */
export interface LocateTarget {
  start: number;
  end: number;
  /** `passage` = select the exact range; `section` = scroll there, select nothing. */
  kind: 'passage' | 'section';
}

export function locateTargetOf(annotation: AnnotationView): LocateTarget | null {
  const range = annotation.line_range;
  if (annotation.scope === 'page' || !Array.isArray(range) || range.length !== 2) return null;
  const [start, end] = range;
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end < start) return null;
  return { start, end, kind: annotation.drifted === true ? 'section' : 'passage' };
}

/** The one sentence `定位`'s tooltip says: where it goes, and why it goes there. */
function locateTitle(annotation: AnnotationView, target: LocateTarget | null): string {
  if (target === null) return '这篇笔记没有可定位的位置';
  if (target.kind === 'section') {
    const heading = headingOf(annotation);
    return heading === null ? '原文已变动，跳到笔记开头' : `原文已变动，跳到章节「${heading}」`;
  }
  return '跳到原文';
}

/**
 * The passage a remark is about, trimmed to one readable line. The quote is a pointer, not the
 * content: the comment underneath is what the user wrote.
 */
function quoteOf(annotation: AnnotationView): string | null {
  const exact = annotation.anchor?.exact;
  if (typeof exact !== 'string' || exact.trim() === '') return null;
  const oneLine = exact.trim().replace(/\s+/g, ' ');
  return oneLine.length > 80 ? `${oneLine.slice(0, 79)}…` : oneLine;
}

export function AnnotationsPanel({
  annotations,
  scope = 'page',
  activeNotePath = null,
  onAddPage,
  onLocate,
  onToggleStatus,
  onDelete,
  onEmptyAction,
  emptyTitle,
  emptyActionLabel = '+ 整页',
  actions,
}: AnnotationsPanelProps): JSX.Element {
  return (
    <div class="ark-annotations">
      <div class="ark-annotation-bar">
        <button type="button" class="ark-annotation-add" onClick={onAddPage}>
          + 整页
        </button>
        {actions !== undefined && actions !== null && (
          <div class="ark-annotation-bar-actions">{actions}</div>
        )}
      </div>

      {annotations.length === 0 ? (
        <EmptyState
          title={emptyTitle ?? (activeNotePath ? '这篇笔记还没有批注' : '还没有批注')}
          description="打开一篇笔记，或在上面选一段文字，把看到的问题记下来。"
          actionLabel={emptyActionLabel}
          onAction={onEmptyAction}
        />
      ) : (
        <ul class="ark-annotation-list">
          {annotations.map((annotation) => (
            <AnnotationRow
              key={annotation.id}
              annotation={annotation}
              scope={scope}
              onLocate={onLocate}
              onToggleStatus={onToggleStatus}
              onDelete={onDelete}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function AnnotationRow({
  annotation,
  scope,
  onLocate,
  onToggleStatus,
  onDelete,
}: {
  annotation: AnnotationView;
  scope: AnnotationListScope;
  onLocate?: (annotation: AnnotationView) => void;
  onToggleStatus?: (annotation: AnnotationView) => void;
  onDelete?: (annotation: AnnotationView) => void;
}): JSX.Element {
  const heading = headingOf(annotation);
  const quote = quoteOf(annotation);
  const resolved = annotation.status === 'resolved';
  const target = locateTargetOf(annotation);
  const drifted = annotation.drifted === true;

  return (
    <li class="ark-annotation-row" data-status={annotation.status} data-tag={annotation.tag}>
      <div class="ark-annotation-meta">
        <StatusBadge tone={TAG_TONES[annotation.tag] ?? 'neutral'} label={tagLabel(annotation.tag)} />
        {heading !== null && <span class="ark-annotation-heading">{heading}</span>}
        {scope === 'all' && <span class="ark-annotation-path">{annotation.note_path}</span>}
        {drifted && (
          <span class="ark-annotation-drift">原文已变动（按章节参考）</span>
        )}
      </div>

      {quote !== null && (
        <blockquote class="ark-annotation-quote">{quote}</blockquote>
      )}
      <p class="ark-annotation-comment">{annotation.comment}</p>
      {annotation.agent_note !== undefined && annotation.agent_note !== null && (
        <p class="ark-annotation-agent-note">Agent 备注：{annotation.agent_note}</p>
      )}

      <div class="ark-annotation-actions">
        {onLocate !== undefined && (
          <button
            type="button"
            class="ark-annotation-locate"
            data-locate-kind={target?.kind ?? 'none'}
            onClick={() => onLocate(annotation)}
            title={locateTitle(annotation, target)}
          >
            定位
          </button>
        )}
        {onToggleStatus !== undefined && (
          <button
            type="button"
            class="ark-annotation-status"
            onClick={() => onToggleStatus(annotation)}
          >
            {resolved ? '重新打开' : '标为已解决'}
          </button>
        )}
        {onDelete !== undefined && (
          <button
            type="button"
            class="ark-annotation-delete"
            onClick={() => onDelete(annotation)}
          >
            删除
          </button>
        )}
      </div>
    </li>
  );
}
