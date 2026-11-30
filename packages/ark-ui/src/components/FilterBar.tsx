/**
 * FilterBar — one row that narrows a list: one or two segmented filter groups, a search input,
 * and a right-hand slot for the host's own actions (clear filters, refresh, …).
 *
 * Everything interactive is a native `<button>`/`<input>`, so keyboard focus and activation come
 * from the browser. Each segment group carries `role="group"` + its own `aria-label` so a screen
 * reader announces what that group filters; each segment carries `aria-pressed` so the active one
 * is announced as pressed.
 *
 * Two dimensions are the normal case for a review list (`当前页 / 全部笔记` × `未解决 / 已解决 /
 * 全部`) and they are genuinely independent, so a second group is first-class rather than a host
 * pasting two bars together. Both groups stay in one row: two stacked filter rows would read as
 * two separate filters for the same list.
 */

import type { ComponentChildren, JSX } from 'preact';

export interface FilterBarSegment {
  value: string;
  label: string;
  /** Optional tally shown next to the label; omitted stays omitted, never printed. */
  count?: number;
}

/** One segmented group: its own accessible name and its own pressed value. */
export interface FilterBarGroup {
  segments: readonly FilterBarSegment[];
  activeSegment?: string;
  onSegmentChange?: (value: string) => void;
  /** Accessible name for this group, e.g. 「按状态筛选」. */
  label: string;
}

export interface FilterBarProps {
  /** Segmented filter options; omit for a search-only bar. */
  segments?: readonly FilterBarSegment[];
  /** Which segment value is pressed now. */
  activeSegment?: string;
  onSegmentChange?: (value: string) => void;
  /** A second, independent segment group (e.g. the scope beside the status). */
  secondary?: FilterBarGroup;
  /** The search box's controlled text; omit for a segments-only bar. */
  searchText?: string;
  onSearchChange?: (text: string) => void;
  searchPlaceholder?: string;
  /** Accessible name for the first segment group, e.g. 「按状态筛选」. */
  label?: string;
  /** Host actions at the right end of the bar (a clear-filters or refresh button). */
  actions?: ComponentChildren;
}

/** One segmented group; both groups in the bar are built by this one function. */
function SegmentGroup({
  segments,
  active,
  onSelect,
  label,
}: {
  segments: readonly FilterBarSegment[];
  active: string | undefined;
  onSelect: ((value: string) => void) | undefined;
  label: string;
}): JSX.Element {
  return (
    <div class="ark-filterbar-segments" role="group" aria-label={label}>
      {segments.map((segment) => {
        const pressed = segment.value === active;
        return (
          <button
            key={segment.value}
            type="button"
            class="ark-filterbar-segment"
            aria-pressed={pressed}
            onClick={() => onSelect?.(segment.value)}
          >
            {segment.label}
            {segment.count !== undefined && (
              <span class="ark-filterbar-count">{segment.count}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}

export function FilterBar({
  segments,
  activeSegment,
  onSegmentChange,
  secondary,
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
        <SegmentGroup
          segments={segments}
          active={activeSegment}
          onSelect={onSegmentChange}
          label={label}
        />
      )}

      {secondary !== undefined && secondary.segments.length > 0 && (
        <SegmentGroup
          segments={secondary.segments}
          active={secondary.activeSegment}
          onSelect={secondary.onSegmentChange}
          label={secondary.label}
        />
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
