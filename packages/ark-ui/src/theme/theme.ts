/**
 * Theme controller for Ark UI.
 *
 * A theme is a preset plus an optional accent override, applied to one container root via the
 * `data-ark-theme` attribute and at most one inline `--ark-*` variable. Contract:
 *  - `host` (the default) writes NOTHING — no attribute, no inline variable — so the Obsidian
 *    host's native theme stays untouched (see `tokens.css`: there is no `[data-ark-theme=host]`
 *    rule, by design);
 *  - every preset name and colour string is normalized defensively: invalid input falls back to
 *    the safe default instead of throwing or writing a broken value.
 */

/** Container-root attribute carrying the active preset. */
export const ARK_THEME_ATTRIBUTE = 'data-ark-theme';

export const THEME_PRESETS = ['host', 'neutral', 'paper', 'contrast'] as const;
export type ArkThemePreset = (typeof THEME_PRESETS)[number];

export const DEFAULT_THEME_PRESET: ArkThemePreset = 'host';

export interface ArkTheme {
  preset: ArkThemePreset;
  /** Inline accent override (`#rgb`/`#rrggbb`), or null for "preset/host default". */
  accent: string | null;
}

const PRESET_SET: ReadonlySet<string> = new Set(THEME_PRESETS);

/** Any unknown / mistyped / missing preset collapses to `host`. Never throws. */
export function normalizePreset(value: unknown): ArkThemePreset {
  return typeof value === 'string' && PRESET_SET.has(value) ? (value as ArkThemePreset) : DEFAULT_THEME_PRESET;
}

const HEX3 = /^#([0-9a-f])([0-9a-f])([0-9a-f])$/i;
const HEX6 = /^#([0-9a-f]{6})$/i;

/**
 * Normalize an accent override: valid hex in, exact lowercase `#rrggbb` out; anything else
 * (empty, named colours, rgb(), wrong lengths, non-strings) is "no override".
 */
export function normalizeAccent(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  const three = HEX3.exec(trimmed);
  if (three) return `#${three[1]}${three[1]}${three[2]}${three[2]}${three[3]}${three[3]}`.toLowerCase();
  const six = HEX6.exec(trimmed);
  return six ? `#${six[1].toLowerCase()}` : null;
}

/** Defensive read of saved `{preset, accent}` data of arbitrary shape. */
export function normalizeTheme(value: unknown): ArkTheme {
  const source = value && typeof value === 'object' ? (value as { preset?: unknown; accent?: unknown }) : {};
  return { preset: normalizePreset(source.preset), accent: normalizeAccent(source.accent) };
}

/**
 * Write the theme onto a container root. Full overwrite and idempotent: whatever a previous
 * call left on the element (attribute, inline accent) is cleaned up in the same pass, so
 * switching presets or resetting the accent never leaves stale inline style behind.
 */
export function applyTheme(target: Element, theme: ArkTheme | null | undefined): void {
  if (!target) return;
  const { preset, accent } = normalizeTheme(theme);
  if (preset === DEFAULT_THEME_PRESET) target.removeAttribute(ARK_THEME_ATTRIBUTE);
  else target.setAttribute(ARK_THEME_ATTRIBUTE, preset);
  const style = (target as HTMLElement).style;
  if (!style) return;
  if (accent) style.setProperty('--ark-accent', accent);
  else style.removeProperty('--ark-accent');
}

/** Restrained preset palette for pickers; a custom hex beyond this set is still accepted. */
export const ACCENT_PALETTE = [
  { value: '#4f8a8b', label: '青碧' },
  { value: '#6c5ce7', label: '缥紫' },
  { value: '#b3462f', label: '赭石' },
  { value: '#3f8f5f', label: '竹绿' },
  { value: '#9a7b28', label: '秋香' },
] as const;
