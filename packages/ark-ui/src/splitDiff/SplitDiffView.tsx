/**
 * `SplitDiffView` — host-agnostic side-by-side before/after diff with CJK+Latin word-level
 * highlighting (see the sibling `diffModel` / `structuredDiff` / `wordDiff` modules).
 *
 * Contract highlights:
 *  - two input forms: raw unified diff text (`diff`) or structured per-file before/after pairs
 *    (`files`; wins when both are given);
 *  - every state renders visibly: loading, error (`role="alert"`), empty, and per-file content
 *    with path headers, hunk sections and +/- text markers (semantics never rest on colour alone);
 *  - async loader contract: `load` re-runs whenever `generation` changes, and a stale response
 *    that resolves LATE is silently discarded — it can never overwrite newer view state;
 *  - narrow containers: `layout="auto"` (the default) keeps the two columns on wide panels and
 *    lets CSS container queries stack old-above-new when the sidebar is narrow; hosts can also
 *    force `layout="split"` / `layout="stacked"`.
 */

import { render } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import { type DiffCell, type DiffFile, type DiffFileStatus, type DiffRow, parseUnifiedDiff } from './diffModel';
import { createGenerationGuard, type GenerationGuard } from './generationGuard';
import { diffStructuredFiles, type SplitDiffFileInput } from './structuredDiff';
import { diffWords, type WordSegment } from './wordDiff';

export type SplitDiffLayout = 'auto' | 'split' | 'stacked';

/** Anything a `load` call may resolve with: unified text, structured files, or a mix. */
export type SplitDiffLoadData =
  | string
  | SplitDiffFileInput[]
  | { diff?: string; files?: SplitDiffFileInput[] };

export interface SplitDiffViewProps {
  /** Raw unified diff text. */
  diff?: string;
  /** Structured per-file before/after pairs; wins over `diff` when both are given. */
  files?: SplitDiffFileInput[];
  /** Async loader; re-invoked with the current `generation` whenever it changes. */
  load?: (generation: number) => Promise<SplitDiffLoadData>;
  /** Bump this to re-run `load` for newer data (defaults to 0 → one initial load). */
  generation?: number;
  /** Force the visible loading state (e.g. while the host itself is fetching). */
  loading?: boolean;
  /** Force an error message; wins over loader failures. */
  error?: string | null;
  /** `auto` (default) lets CSS decide between two columns and stacked rows. */
  layout?: SplitDiffLayout;
}

const STATUS_LABEL: Record<DiffFileStatus, string> = { added: '新增', deleted: '删除', modified: '修改' };

function normalizeLoadData(data: SplitDiffLoadData): { diff?: string; files?: SplitDiffFileInput[] } {
  if (typeof data === 'string') return { diff: data };
  if (Array.isArray(data)) return { files: data };
  return data && typeof data === 'object' ? data : {};
}

function parseInputs(diff?: string, files?: SplitDiffFileInput[]): DiffFile[] {
  if (files !== undefined) return diffStructuredFiles(files);
  if (typeof diff === 'string') return parseUnifiedDiff(diff);
  return [];
}

function StateBlock({ text, alert = false }: { text: string; alert?: boolean }) {
  return (
    <div class={`ark-diff ark-diff-state${alert ? ' ark-diff-state-error' : ''}`} role={alert ? 'alert' : undefined}>
      {text}
    </div>
  );
}

function CellView({
  cell,
  segments,
  dup = false,
}: {
  cell: DiffCell;
  segments: WordSegment[] | null;
  dup?: boolean;
}) {
  // The marker is the text-level semantics: +/- for edits, a blank gutter for context.
  const marker = cell.kind === 'context' ? ' ' : cell.kind === 'del' ? '-' : '+';
  return (
    <span class={`ark-diff-cell ark-diff-kind-${cell.kind}${dup ? ' ark-diff-cell-dup' : ''}`}>
      <span class="ark-diff-marker">{marker}</span>
      <span class="ark-diff-text">
        {segments
          ? segments.map((seg, i) =>
              seg.kind === 'same' ? (
                <span key={i}>{seg.text}</span>
              ) : seg.kind === 'add' ? (
                <ins class="ark-diff-word ark-diff-word-ins" key={i}>
                  {seg.text}
                </ins>
              ) : (
                <del class="ark-diff-word ark-diff-word-del" key={i}>
                  {seg.text}
                </del>
              ),
            )
          : (cell.text)}
      </span>
    </span>
  );
}

function RowView({ row }: { row: DiffRow }) {
  // Word-level marks only make sense when both sides exist as a del/add pair.
  const paired = row.left?.kind === 'del' && row.right?.kind === 'add';
  const word = paired && row.left && row.right ? diffWords(row.left.text, row.right.text) : null;
  // In stacked mode a context row would repeat the same text twice; the right cell hides then.
  const duplicateContext = row.left?.kind === 'context' && row.right?.kind === 'context';
  return (
    <div class="ark-diff-row">
      {row.left ? (
        <CellView cell={row.left} segments={word?.old ?? null} />
      ) : (
        <span class="ark-diff-cell ark-diff-cell-empty" aria-hidden="true" />
      )}
      {row.right ? (
        <CellView cell={row.right} segments={word?.new ?? null} dup={duplicateContext} />
      ) : (
        <span class="ark-diff-cell ark-diff-cell-empty" aria-hidden="true" />
      )}
    </div>
  );
}

function FileView({ file }: { file: DiffFile }) {
  const status = STATUS_LABEL[file.status];
  const label = file.path === '' ? '变更' : file.path;
  const hasRows = file.hunks.some((hunk) => hunk.rows.length > 0);
  return (
    <section class="ark-diff-file" aria-label={`${label}（${status}）`}>
      <header class="ark-diff-file-head">
        <span class="ark-diff-file-path">{label}</span>
        <span class="ark-diff-file-status" data-status={file.status}>
          {status}
        </span>
      </header>
      {file.hunks.map((hunk, i) => (
        <div class="ark-diff-hunk" key={i}>
          {hunk.header !== '' && <div class="ark-diff-hunk-header">{hunk.header}</div>}
          <div class="ark-diff-rows">
            {hunk.rows.map((row, r) => (
              <RowView row={row} key={r} />
            ))}
          </div>
        </div>
      ))}
      {!hasRows && <div class="ark-diff-state ark-diff-state-inline">（无行级变更）</div>}
    </section>
  );
}

export function SplitDiffView({
  diff,
  files,
  load,
  generation = 0,
  loading,
  error,
  layout = 'auto',
}: SplitDiffViewProps) {
  const [loaded, setLoaded] = useState<{ diff?: string; files?: SplitDiffFileInput[] } | null>(null);
  const [busy, setBusy] = useState(load !== undefined);
  const [asyncError, setAsyncError] = useState<string | null>(null);
  const guardRef = useRef<GenerationGuard | null>(null);
  if (!guardRef.current) guardRef.current = createGenerationGuard();

  useEffect(() => {
    if (!load) {
      setBusy(false);
      return;
    }
    setBusy(true);
    void guardRef.current!.run(async () => normalizeLoadData(await load(generation))).then(
      (data) => {
        if (data === null) return; // a newer generation superseded this one — stay silent
        setLoaded(data);
        setAsyncError(null);
        setBusy(false);
      },
      (cause: unknown) => {
        // `run` only rethrows when this run is still the newest one.
        setAsyncError(cause instanceof Error ? cause.message : String(cause));
        setBusy(false);
      },
    );
  }, [load, generation]);

  const message = error ?? asyncError;
  if (message) return <StateBlock text={message} alert />;
  if (busy || loading) return <StateBlock text="载入中…" />;

  // Explicit props are the live inputs; the loaded payload fills in when no props were given.
  const source =
    files !== undefined ? { files } : typeof diff === 'string' ? { diff } : loaded ?? {};
  const parsed = parseInputs(source.diff, source.files);
  if (parsed.length === 0) return <StateBlock text="没有变更内容" />;

  return (
    <div class={`ark-diff ark-diff--${layout}`} role="region" aria-label="快照前后对比">
      {parsed.map((file, i) => (
        <FileView file={file} key={`${file.path}:${i}`} />
      ))}
    </div>
  );
}

/**
 * Imperative mounting helper for host shells that build DOM directly (Obsidian views today,
 * anything else tomorrow). Returns an unmount function; call it before dropping the container.
 */
export function mountSplitDiffView(target: HTMLElement, props: SplitDiffViewProps): () => void {
  render(<SplitDiffView {...props} />, target);
  return () => render(null, target);
}
