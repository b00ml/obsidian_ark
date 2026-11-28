/**
 * Thin adapters that mount shared `ark-ui` primitives into the views' imperative DOM.
 *
 * Same shape as `pendingActionCard.ts`: the host view keeps building its panel with
 * Obsidian's DOM helpers, and one mount call drops a primitive into a fresh child instead
 * of a hand-built equivalent (DESIGN.md §5: 禁止就地手搓). Plain DOM, not `createDiv` —
 * the mount point is created with the container's own document, so it works in tests too.
 */

import {
  EmptyState,
  StatusBadge,
  h,
  render,
  type EmptyStateProps,
  type StatusBadgeProps,
} from '../../ark-ui/src/index';

/**
 * Draw the shared empty state (title, one hint line, one way out) into `container`.
 *
 * The primitive mounts into a fresh child of `container` — never into the container itself,
 * which the view may rebuild imperatively afterwards and must not be diffed by Preact.
 * The views rebuild their whole root per render, so the mount node is discarded with the
 * rest and needs no explicit unmount.
 */
export function renderEmptyState(container: HTMLElement, props: EmptyStateProps): void {
  const mount = container.ownerDocument.createElement('div');
  container.appendChild(mount);
  render(h(EmptyState, props), mount);
}

/** Draw one shared status badge into `container` (its own fresh child, same reason as above). */
export function renderStatusBadge(container: HTMLElement, props: StatusBadgeProps): void {
  const mount = container.ownerDocument.createElement('span');
  container.appendChild(mount);
  render(h(StatusBadge, props), mount);
}
