/**
 * Thin adapters that mount shared `ark-ui` primitives into the views' imperative DOM.
 *
 * Same shape as `pendingActionCard.ts`: the host view keeps building its panel with
 * Obsidian's DOM helpers, and one mount call drops a primitive into a fresh child instead
 * of a hand-built equivalent (DESIGN.md §5: 禁止就地手搓). Plain DOM, not `createDiv` —
 * the mount point is created with the container's own document, so it works in tests too.
 */

import {
  AnnotationsPanel,
  EmptyState,
  StatusBadge,
  h,
  render,
  type AnnotationsPanelProps,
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

/**
 * The annotation panel's mount node, created once and reused.
 *
 * The panel owns hook state — its 20-step undo stack and the open row editor — so handing it a
 * brand-new mount node on every render would remount the component and silently wipe that state
 * after each action. That is not a theoretical hazard: `AnnotationsView` re-renders after every
 * write, so with a fresh node `↩ 撤销` would be dead on arrival while every jsdom test stayed
 * green (the test mounts the panel once).
 *
 * A stable node that is detached and re-appended keeps the rendered subtree, and therefore the
 * component instances, alive across the host's rebuilds.
 */
export function annotationsPanelMount(container: HTMLElement): HTMLElement {
  const existing = container.querySelector<HTMLElement>(':scope > [data-ark-annotations-mount]');
  if (existing !== null) return existing;
  const mount = container.ownerDocument.createElement('div');
  mount.setAttribute('data-ark-annotations-mount', '');
  container.appendChild(mount);
  return mount;
}

/**
 * Draw the shared annotation panel into a persistent `mount` node (see `annotationsPanelMount`).
 *
 * Re-rendering into the same node updates the existing component tree instead of replacing it,
 * which is what keeps the panel's own state — the undo stack above all — across a host rebuild.
 */
export function renderAnnotationsPanel(
  mount: HTMLElement,
  props: AnnotationsPanelProps,
): void {
  render(h(AnnotationsPanel, props), mount);
}

/** One-shot mount for hosts that render the panel exactly once (kept for that case). */
export function mountAnnotationsPanel(
  container: HTMLElement,
  props: AnnotationsPanelProps,
): void {
  renderAnnotationsPanel(annotationsPanelMount(container), props);
}
