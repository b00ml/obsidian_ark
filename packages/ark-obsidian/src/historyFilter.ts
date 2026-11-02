import type { HistoryEntry } from './historyLineParser';

export interface HistoryFilter {
  source: string;
  path: string;
}

export interface HistoryArgs {
  source?: string;
  path?: string;
  diff?: boolean;
}

export type UndoArgs = { commit: string } | { from: string; to: string };

export const emptyFilter = (): HistoryFilter => ({ source: '', path: '' });

const isFiltered = (filter: HistoryFilter) => filter.source.trim() !== '' || filter.path.trim() !== '';

/** Arguments for Core's `history` tool; blank filters are left out. */
export function historyArgs(filter: HistoryFilter, opts: { diff?: boolean } = {}): HistoryArgs {
  const args: HistoryArgs = {};
  const source = filter.source.trim();
  const path = filter.path.trim();
  if (source) args.source = source;
  if (path) args.path = path;
  if (opts.diff) args.diff = true;
  return args;
}

/** Sources for the filter dropdown: those seen in the list plus the active one. */
export function sourceOptions(entries: HistoryEntry[], active = ''): string[] {
  const sources = new Set(entries.map((e) => e.source).filter(Boolean));
  if (active) sources.add(active);
  return [...sources].sort();
}

/**
 * Arguments for Core's `undo`. `entries` is newest first. A range is only offered for a
 * contiguous, unfiltered selection: Core undoes every Ark commit between `from` and `to`,
 * which would include commits a filter hides.
 */
export function undoArgs(entries: HistoryEntry[], selected: string[], filter: HistoryFilter): UndoArgs | null {
  if (selected.length === 0) return null;
  if (selected.length === 1) return { commit: selected[0] };
  if (isFiltered(filter)) return null;
  const indexes = selected.map((sha) => entries.findIndex((e) => e.sha === sha)).sort((a, b) => a - b);
  if (indexes[0] < 0) return null;
  for (let i = 1; i < indexes.length; i++) {
    if (indexes[i] !== indexes[i - 1] + 1) return null;
  }
  return { from: entries[indexes[indexes.length - 1]].sha, to: entries[indexes[0]].sha };
}
