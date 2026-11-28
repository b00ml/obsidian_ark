/**
 * StatusBadge — a status word wearing a status colour, at low saturation.
 *
 * DESIGN.md: 状态色只表状态，不做装饰. The five tones map onto the `--ark-*` status tokens the
 * host supplies (`--ark-ok/warn/danger` plus neutral text and the accent); an unknown tone falls
 * back to neutral rather than leaking arbitrary input into a class name.
 */

import type { JSX } from 'preact';

export const STATUS_BADGE_TONES = ['success', 'warning', 'danger', 'neutral', 'accent'] as const;
export type StatusBadgeTone = (typeof STATUS_BADGE_TONES)[number];

const TONE_SET: ReadonlySet<string> = new Set(STATUS_BADGE_TONES);

export interface StatusBadgeProps {
  tone?: StatusBadgeTone;
  /** The status word itself, e.g. 「已确认」/「推断」/「失败」. */
  label: string;
  /** Optional hover text (e.g. an entry id a host keeps out of the copy); omitted stays omitted. */
  title?: string;
}

export function StatusBadge({ tone = 'neutral', label, title }: StatusBadgeProps): JSX.Element {
  const safeTone = TONE_SET.has(tone) ? tone : 'neutral';
  return <span class={`ark-badge ark-badge-${safeTone}`} title={title}>{label}</span>;
}
