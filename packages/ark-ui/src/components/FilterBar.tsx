/**
 * FilterBar — one row that narrows a list: a segmented filter control, a search input, and a
 * right-hand slot for the host's own actions (clear filters, refresh, …).
 *
 * Everything interactive is a native `<button>`/`<input>`, so keyboard focus and activation come
 * from the browser. The segment group carries `role="group"` + an `aria-label` so a screen reader
 * announces what the buttons filter; each segment carries `aria-pressed` so the active one is
 * announced as pressed.
 */

import type { ComponentChildren, JSX } from 'preact';

export interface FilterBarSegment {
  value: string;
  label: string;
  /** Optional tally shown next to the label; omitted stays omitted, never printed. */
  count?: number;
}

export interface FilterBarProps {
  /** Segmented filter options; omit for a search-only bar. */
  segments?: readonly FilterBarSegment[];
  /** Which segment value is pressed now. */
  activeSegment?: string;
  onSegmentChange?: (value: string) => void;
  /** The search box's controlled text; omit for a segments-only bar. */
  searchText?: string;
  onSearchChange?: (text: string) => void;
  searchPlaceholder?: string;
  /** Accessible name for the segment group, e.g. 「按状态筛选」. */
  label?: string;
  /** Host actions at the right end of the bar (a clear-filters or refresh button). */
  actions?: ComponentChildren;
}

export function FilterBar({
  segments,
  activeSegment,
  onSegmentChange,
  searchText,
  onSearchChange,
  searchPlaceholder,
  label = '筛选',
  actions,
}: FilterBarProps): JSX.Element {
  const hasSearch = searchText !== undefined || onSearchChange !== undefined;

  return (
    <div class="ark-filterbar">
      {segments !== undefined && segments.length > 0 && (
        <div class="ark-filterbar-segments" role="group" aria-label={label}>
          {segments.map((segment) => {
            const pressed = segment.value === activeSegment;
            return (
              <button
                key={segment.value}
                type="button"
                class="ark-filterbar-segment"
                aria-pressed={pressed}
                onClick={() => onSegmentChange?.(segment.value)}
              >
                {segment.label}
                {segment.count !== undefined && (
                  <span class="ark-filterbar-count">{segment.count}</span>
                )}
              </button>
            );
          })}
        </div>
      )}

      {hasSearch && (
        <input
          type="search"
          class="ark-filterbar-search"
          value={searchText ?? ''}
          placeholder={searchPlaceholder ?? '搜索'}
          aria-label={label}
          onInput={(event) => onSearchChange?.((event.target as HTMLInputElement).value)}
        />
      )}

      {actions !== undefined && actions !== null && (
        <div class="ark-filterbar-actions">{actions}</div>
      )}
    </div>
  );
}
