/**
 * Session list text: the one line a row shows, without the panel having to know how to phrase it.
 */

import type { SessionSummary } from './chatClient';

/** `2026-11-16T18:35:09+08:00` → `11-16 18:35`; anything unparseable is passed through. */
export function formatWhen(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return iso.slice(0, 16);
  const pad = (value: number): string => String(value).padStart(2, '0');
  return `${pad(at.getMonth() + 1)}-${pad(at.getDate())} ${pad(at.getHours())}:${pad(at.getMinutes())}`;
}

/** Token counts are read at a glance, so a long number is rounded: 23304 → 23.3k. */
export function shortTokens(tokens: number): string {
  if (!Number.isFinite(tokens) || tokens <= 0) return '0';
  if (tokens < 1000) return String(Math.round(tokens));
  const thousands = tokens / 1000;
  if (thousands < 100) return `${thousands.toFixed(1).replace(/\.0$/, '')}k`;
  return `${Math.round(thousands)}k`;
}

/**
 * The secondary line of a session row: how long the conversation is and what it cost.
 *
 * No clock. A date on the row competes with the title for the same glance and says nothing about
 * what the conversation was about; it is still available as a tooltip (see `sessionAge`).
 */
export function sessionMeta(row: SessionSummary): string {
  const parts = [`${row.turns} 轮`];
  if (row.tokens > 0) parts.push(`${shortTokens(row.tokens)} tok`);
  return parts.join(' · ');
}

/** `上次更新 11-16 18:35`: for a tooltip, not for the row itself. */
export function sessionAge(row: SessionSummary): string {
  return `上次更新 ${formatWhen(row.updated_at)}`;
}

/** A conversation with no title of its own still needs something to click. */
export function sessionTitle(row: SessionSummary): string {
  const title = (row.title ?? '').trim();
  return title === '' ? '未命名对话' : title;
}
