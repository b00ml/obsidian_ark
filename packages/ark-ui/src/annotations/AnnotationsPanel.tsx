/**
 * AnnotationsPanel — one note's review remarks, or the vault's, as a flat list.
 *
 * Design constraints this file obeys (root `DESIGN.md`):
 *  - no nested cards: a row is grouping by alignment and whitespace, never by another border;
 *  - secondary actions (`定位`/`编辑`/`解决`/`删除`) start hidden and appear on hover or
 *    focus-within, with `pointer-events: none` while hidden so an invisible button cannot eat a
 *    click;
 *  - every control is a native `<button>`/form element, and status colours come from the shared
 *    `StatusBadge` tones rather than ad-hoc colours.
 *
 * The panel is host-agnostic on purpose: it receives already-fetched annotations and reports
 * intents back. Transport (HTTP), anchoring decisions and the page-comment prompt live in the
 * shell. The one piece of state it does own is the undo stack — that is bookkeeping about what
 * the user just did in this panel, and keeping it here means every host gets the same 20 steps.
 */

import { useState } from 'preact/hooks';
import type { ComponentChildren, JSX } from 'preact';
import { EmptyState } from '../components/EmptyState';
import { FilterBar } from '../components/FilterBar';
import { StatusBadge } from '../components/StatusBadge';

/** The five intents a review remark may carry, mapped to their label and status tone. */
export const ANNOTATION_TAGS = ['delete', 'rewrite', 'expand', 'verify', 'idea'] as const;
export type AnnotationTag = (typeof ANNOTATION_TAGS)[number];

/**
 * The one label table for the five intents. Exported because a host renders the same
 * vocabulary outside the panel — the selection bar's `加批注` picker — and two label tables
 * would eventually disagree about what `delete` is called.
 */
export const ANNOTATION_TAG_LABELS: Record<AnnotationTag, string> = {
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

/** The status filter the list is narrowed to. `all` is a query value, never a stored status. */
export const ANNOTATION_STATUS_FILTERS = ['open', 'resolved', 'all'] as const;
export type AnnotationStatusFilter = (typeof ANNOTATION_STATUS_FILTERS)[number];

const STATUS_FILTER_LABELS: Record<AnnotationStatusFilter, string> = {
  open: '未解决',
  resolved: '已解决',
  all: '全部',
};

/**
 * How many UI edits the `↩ 撤销` stack keeps.
 *
 * Twenty is the ceiling the spec names: deep enough to cover a burst of review edits, shallow
 * enough that the button never claims to undo work from another session (the stack is memory
 * only — it dies with the panel, because the disk state it would restore is not snapshotted).
 */
export const ANNOTATION_UNDO_LIMIT = 20;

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

/** The edit a row's inline editor produces: the two things a reviewer rewrites. */
export interface AnnotationEdit {
  comment: string;
  tag: AnnotationTag;
}

/**
 * One reversible UI action, described in full so the host can replay it backwards.
 *
 * The panel records what it *knows* — the row before a delete, both sides of an edit, the row a
 * create produced — and the host turns the descriptor back into its own transport call. The panel
 * never guesses a transport.
 *
 * A recreated remark comes back under a new id: ids are per-file bookkeeping, and the content
 * (what a reviewer actually reads) is restored exactly. The host reloads from disk afterwards, so
 * what the panel shows and what is stored never disagree.
 *
 * `清理已解决` is deliberately *not* here. Pruning is a one-way door in the API — there is no way
 * to put a pruned remark back — so offering it to `↩ 撤销` would be a button that lies. It gets a
 * second confirmation instead.
 */
export type AnnotationUndoStep =
  | { kind: 'create'; annotation: AnnotationView }
  | { kind: 'update'; before: AnnotationView; after: AnnotationView }
  | { kind: 'delete'; annotation: AnnotationView };

/**
 * The stack after one more step: newest last, oldest dropped past the limit.
 *
 * Exported so a host test can pin the capacity rule without driving twenty clicks through the DOM.
 */
export function pushUndoStep(
  stack: readonly AnnotationUndoStep[],
  step: AnnotationUndoStep,
): AnnotationUndoStep[] {
  const next = [...stack, step];
  return next.length > ANNOTATION_UNDO_LIMIT ? next.slice(next.length - ANNOTATION_UNDO_LIMIT) : next;
}

export interface AnnotationsPanelProps {
  annotations: readonly AnnotationView[];
  /** `page` = the current note only, `all` = every note; a vault-wide list names each path. */
  scope?: AnnotationListScope;
  /**
   * The one remark the host wants the reader to see right now (an editor underline was clicked).
   * Highlighting is the panel's job because the panel is what draws rows; scrolling is the host's.
   */
  highlightedId?: string | null;
  /** The status the list is narrowed to; undefined hides the filter row entirely. */
  statusFilter?: AnnotationStatusFilter;
  /** Per-note open count, for the two scope tallies (`当前页 N` / `全部笔记 M`). */
  openCounts?: Record<string, number>;
  /** How many settled remarks a `清理已解决` would prune; 0 disables the action. */
  resolvedCount?: number;
  /** The note the panel follows; an empty list plus this path is a real empty state. */
  activeNotePath?: string | null;
  /**
   * `+ 整页`: the host prompts for the words and stores the remark. Returning the created
   * annotation is what makes the create undoable; a host that returns nothing simply gets no
   * undo entry for it.
   */
  onAddPage: () => void | AnnotationView | null | Promise<AnnotationView | null | void>;
  onScopeChange?: (scope: AnnotationListScope) => void;
  onStatusFilterChange?: (status: AnnotationStatusFilter) => void;
  onLocate?: (annotation: AnnotationView) => void;
  onToggleStatus?: (annotation: AnnotationView) => void;
  onEdit?: (annotation: AnnotationView, edit: AnnotationEdit) => void;
  onDelete?: (annotation: AnnotationView) => void;
  /** `一键交给 Agent 改稿`: hand every open remark on this note to a revision turn. */
  onReviseAll?: () => void;
  /** `单条让 Agent 改`: hand one remark to a revision turn. */
  onReviseOne?: (annotation: AnnotationView) => void;
  /** `复制`: the host fetches the canonical export and copies it. */
  onCopy?: () => void;
  /** `清理已解决`, after the panel's own second confirmation. */
  onClearResolved?: () => void;
  /** `↩ 撤销`: replay one recorded step backwards, through the host's transport. */
  onUndo?: (step: AnnotationUndoStep) => void;
  /** The empty state's one way out, e.g.「+ 整页」. Required — no dead-end empty page. */
  onEmptyAction: () => void;
  emptyTitle?: string;
  emptyActionLabel?: string;
  /** Extra host actions in the top bar (`单条让 Agent 改`, future additions). */
  actions?: ComponentChildren;
}

function tagLabel(tag: AnnotationTag): string {
  return ANNOTATION_TAG_LABELS[tag] ?? tag;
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

/** The row with `changes` applied, as the panel would render it before reloading. */
function applied(annotation: AnnotationView, edit: AnnotationEdit): AnnotationView {
  return { ...annotation, comment: edit.comment, tag: edit.tag };
}

export function AnnotationsPanel({
  annotations,
  scope = 'page',
  highlightedId = null,
  statusFilter,
  openCounts,
  resolvedCount = 0,
  activeNotePath = null,
  onAddPage,
  onScopeChange,
  onStatusFilterChange,
  onLocate,
  onToggleStatus,
  onEdit,
  onDelete,
  onReviseAll,
  onReviseOne,
  onCopy,
  onClearResolved,
  onUndo,
  onEmptyAction,
  emptyTitle,
  emptyActionLabel = '+ 整页',
  actions,
}: AnnotationsPanelProps): JSX.Element {
  const [undoStack, setUndoStack] = useState<AnnotationUndoStep[]>([]);
  const [confirmingClear, setConfirmingClear] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);

  /** Record one reversible action; the host hears about it only when `撤销` is pressed. */
  const record = (step: AnnotationUndoStep): void => setUndoStack((stack) => pushUndoStep(stack, step));

  const addPage = (): void => {
    const answered = onAddPage();
    if (answered === undefined || answered === null) return;
    if (typeof (answered as Promise<unknown>).then === 'function') {
      void (answered as Promise<AnnotationView | null | void>).then((created) => {
        if (created) record({ kind: 'create', annotation: created });
      });
      return;
    }
    record({ kind: 'create', annotation: answered as AnnotationView });
  };

  const undo = (): void => {
    const step = undoStack[undoStack.length - 1];
    if (step === undefined) return;
    setUndoStack((stack) => stack.slice(0, -1));
    onUndo?.(step);
  };

  const toggleStatus = (annotation: AnnotationView): void => {
    const after: AnnotationView = {
      ...annotation,
      status: annotation.status === 'resolved' ? 'open' : 'resolved',
    };
    record({ kind: 'update', before: annotation, after });
    onToggleStatus?.(annotation);
  };

  const saveEdit = (annotation: AnnotationView, edit: AnnotationEdit): void => {
    setEditingId(null);
    record({ kind: 'update', before: annotation, after: applied(annotation, edit) });
    onEdit?.(annotation, edit);
  };

  const clearResolved = (): void => {
    setConfirmingClear(false);
    onClearResolved?.();
  };

  const showsFilters =
    statusFilter !== undefined || onStatusFilterChange !== undefined || onScopeChange !== undefined;
  const canClear = onClearResolved !== undefined && resolvedCount > 0;

  return (
    <div class="ark-annotations">
      <div class="ark-annotation-bar">
        <button type="button" class="ark-annotation-add" onClick={addPage}>
          + 整页
        </button>
        {onReviseAll !== undefined && (
          /* The surface's primary action: everything open on this note, revised in one turn. */
          <button
            type="button"
            class="ark-annotation-revise-all"
            onClick={onReviseAll}
            disabled={openHere(openCounts, activeNotePath) === 0}
            title={
              openHere(openCounts, activeNotePath) === 0
                ? '这篇笔记没有未解决的批注'
                : '把所有未解决的批注交给 Agent 改稿'
            }
          >
            一键交给 Agent 改稿
          </button>
        )}
        {onCopy !== undefined && (
          <button type="button" class="ark-annotation-copy" onClick={onCopy}>
            复制
          </button>
        )}
        {onUndo !== undefined && (
          <button
            type="button"
            class="ark-annotation-undo"
            onClick={undo}
            disabled={undoStack.length === 0}
            title={
              undoStack.length === 0
                ? '没有可撤销的操作'
                : `撤销最近一次操作（还剩 ${undoStack.length} 步）`
            }
          >
            ↩ 撤销
          </button>
        )}
        {actions !== undefined && actions !== null && (
          <div class="ark-annotation-bar-actions">{actions}</div>
        )}
        {onClearResolved !== undefined && (
          <div class="ark-annotation-bar-actions">
            {confirmingClear ? (
              <>
                <span class="ark-annotation-confirm-text" role="status">
                  清理 {resolvedCount} 条已解决？
                </span>
                <button type="button" class="ark-annotation-confirm-yes" onClick={clearResolved}>
                  清理
                </button>
                <button
                  type="button"
                  class="ark-annotation-confirm-no"
                  onClick={() => setConfirmingClear(false)}
                >
                  取消
                </button>
              </>
            ) : (
              <button
                type="button"
                class="ark-annotation-clear"
                onClick={() => setConfirmingClear(true)}
                disabled={!canClear}
                title={canClear ? '删除已解决的批注' : '没有已解决的批注'}
              >
                清理已解决
              </button>
            )}
          </div>
        )}
      </div>

      {showsFilters && (
        <div class="ark-annotation-filters">
          <FilterBar
            secondary={
              onScopeChange === undefined
                ? undefined
                : {
                    label: '按范围筛选',
                    segments: [
                      { value: 'page', label: '当前页', count: openHere(openCounts, activeNotePath) },
                      { value: 'all', label: '全部笔记', count: totalOpen(openCounts) },
                    ],
                    activeSegment: scope,
                    onSegmentChange: (value) => onScopeChange(value === 'all' ? 'all' : 'page'),
                  }
            }
            segments={ANNOTATION_STATUS_FILTERS.map((status) => ({
              value: status,
              label: STATUS_FILTER_LABELS[status],
            }))}
            activeSegment={statusFilter}
            onSegmentChange={(value) =>
              onStatusFilterChange?.(value === 'all' ? 'all' : (value as AnnotationStatusFilter))
            }
            label="按状态筛选"
          />
        </div>
      )}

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
              highlighted={annotation.id === highlightedId}
              editing={editingId === annotation.id}
              onStartEdit={() => setEditingId(annotation.id)}
              onCancelEdit={() => setEditingId(null)}
              onSaveEdit={(edit) => saveEdit(annotation, edit)}
              onLocate={onLocate}
              onToggleStatus={onToggleStatus === undefined ? undefined : () => toggleStatus(annotation)}
              onRevise={onReviseOne === undefined ? undefined : () => onReviseOne(annotation)}
              onDelete={
                onDelete === undefined
                  ? undefined
                  : () => {
                      record({ kind: 'delete', annotation });
                      onDelete(annotation);
                    }
              }
            />
          ))}
        </ul>
      )}
    </div>
  );
}

/** The open count of the note in front, for the `当前页` tally. */
function openHere(counts: Record<string, number> | undefined, path: string | null): number {
  if (counts === undefined || path === null) return 0;
  return counts[path] ?? 0;
}

/** Every note's open remarks added up, for the `全部笔记` tally. */
function totalOpen(counts: Record<string, number> | undefined): number {
  if (counts === undefined) return 0;
  return Object.values(counts).reduce((sum, count) => sum + count, 0);
}

function AnnotationRow({
  annotation,
  scope,
  highlighted,
  editing,
  onStartEdit,
  onCancelEdit,
  onSaveEdit,
  onLocate,
  onToggleStatus,
  onRevise,
  onDelete,
}: {
  annotation: AnnotationView;
  scope: AnnotationListScope;
  highlighted: boolean;
  editing: boolean;
  onStartEdit: () => void;
  onCancelEdit: () => void;
  onSaveEdit: (edit: AnnotationEdit) => void;
  onLocate?: (annotation: AnnotationView) => void;
  onToggleStatus?: () => void;
  onRevise?: () => void;
  onDelete?: () => void;
}): JSX.Element {
  const heading = headingOf(annotation);
  const quote = quoteOf(annotation);
  const resolved = annotation.status === 'resolved';
  const target = locateTargetOf(annotation);
  const drifted = annotation.drifted === true;
  const [draft, setDraft] = useState(annotation.comment);
  const [draftTag, setDraftTag] = useState<AnnotationTag>(annotation.tag);

  const startEdit = (): void => {
    setDraft(annotation.comment);
    setDraftTag(annotation.tag);
    onStartEdit();
  };

  return (
    <li
      class={['ark-annotation-row', highlighted ? 'ark-annotation-row-active' : ''].filter(Boolean).join(' ')}
      data-status={annotation.status}
      data-tag={annotation.tag}
      /* The host scrolls this row into view after an editor underline is clicked, so the row has
         to be findable by the annotation it draws — the id, never its position in the list. */
      data-annotation-id={annotation.id}
      /* A programmatic scroll must not trap the next Tab press; the row is a landmark, not a stop. */
      tabIndex={highlighted ? -1 : undefined}
    >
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

      {editing ? (
        <div class="ark-annotation-editor">
          <textarea
            class="ark-annotation-edit-text"
            rows={3}
            value={draft}
            aria-label="批注正文"
            onInput={(event) => setDraft((event.target as HTMLTextAreaElement).value)}
          />
          <div class="ark-annotation-tag-row" role="group" aria-label="意图标签">
            {ANNOTATION_TAGS.map((tag) => (
              <button
                key={tag}
                type="button"
                class="ark-annotation-tag"
                aria-pressed={draftTag === tag}
                onClick={() => setDraftTag(tag)}
              >
                {tagLabel(tag)}
              </button>
            ))}
          </div>
          <div class="ark-annotation-edit-actions">
            <button
              type="button"
              class="ark-annotation-edit-save"
              disabled={draft.trim() === ''}
              onClick={() => onSaveEdit({ comment: draft.trim(), tag: draftTag })}
            >
              保存
            </button>
            <button type="button" class="ark-annotation-edit-cancel" onClick={onCancelEdit}>
              取消
            </button>
          </div>
        </div>
      ) : (
        <p class="ark-annotation-comment">{annotation.comment}</p>
      )}

      {annotation.agent_note !== undefined && annotation.agent_note !== null && (
        <p class="ark-annotation-agent-note">Agent 备注：{annotation.agent_note}</p>
      )}

      {!editing && (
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
          <button type="button" class="ark-annotation-edit" onClick={startEdit}>
            编辑
          </button>
          {onRevise !== undefined && !resolved && (
            <button
              type="button"
              class="ark-annotation-revise"
              onClick={onRevise}
              title="只把这一条批注交给 Agent 改"
            >
              单条让 Agent 改
            </button>
          )}
          {onToggleStatus !== undefined && (
            <button
              type="button"
              class="ark-annotation-status"
              onClick={onToggleStatus}
            >
              {resolved ? '重新打开' : '标为已解决'}
            </button>
          )}
          {onDelete !== undefined && (
            <button
              type="button"
              class="ark-annotation-delete"
              onClick={onDelete}
            >
              删除
            </button>
          )}
        </div>
      )}
    </li>
  );
}
