/**
 * EmptyState — what a list shows when there is nothing in it: one centred sentence and one way
 * out. A dead-end empty page is banned (DESIGN.md / spec 12): the recovery button is required.
 *
 * `role="status"` makes assistive tech announce the empty state when it appears (a filtered list
 * that suddenly matches nothing is exactly the change a screen-reader user needs to hear).
 */

import type { JSX } from 'preact';

export interface EmptyStateProps {
  title: string;
  /** One short line of context; omit when the title alone says it all. */
  description?: string;
  /** The recovery action's words, e.g. 「清除筛选」/「刷新」. Required — no dead ends. */
  actionLabel: string;
  onAction: () => void;
}

export function EmptyState({ title, description, actionLabel, onAction }: EmptyStateProps): JSX.Element {
  return (
    <div class="ark-empty-state" role="status">
      <div class="ark-empty-title">{title}</div>
      {description !== undefined && description !== '' && (
        <div class="ark-empty-hint">{description}</div>
      )}
      <button type="button" class="ark-empty-action" onClick={onAction}>
        {actionLabel}
      </button>
    </div>
  );
}
