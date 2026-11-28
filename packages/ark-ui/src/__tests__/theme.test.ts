import { describe, expect, it } from 'vitest';
import {
  ARK_THEME_ATTRIBUTE,
  DEFAULT_THEME_PRESET,
  THEME_PRESETS,
  applyTheme,
  normalizeAccent,
  normalizePreset,
  normalizeTheme,
} from '../theme/theme';

/** What the controller wrote onto the element itself (inline), separated from inheritance. */
function inlineVars(el: HTMLElement): string[] {
  const names: string[] = [];
  for (let i = 0; i < el.style.length; i += 1) names.push(el.style.item(i));
  return names.filter((name) => name.startsWith('--ark-'));
}

describe('normalizePreset', () => {
  it('keeps the four known presets', () => {
    expect([...THEME_PRESETS]).toEqual(['host', 'neutral', 'paper', 'contrast']);
    for (const preset of THEME_PRESETS) expect(normalizePreset(preset)).toBe(preset);
  });

  it('falls back to host for unknown, mistyped or missing values without throwing', () => {
    expect(DEFAULT_THEME_PRESET).toBe('host');
    expect(normalizePreset('banana')).toBe('host');
    expect(normalizePreset('HOST ')).toBe('host'); // exact match only; no silent coercion games
    expect(normalizePreset(42)).toBe('host');
    expect(normalizePreset(null)).toBe('host');
    expect(normalizePreset(undefined)).toBe('host');
    expect(normalizePreset({ preset: 'paper' })).toBe('host');
  });
});

describe('normalizeAccent', () => {
  it('normalizes valid hex to lowercase six digits', () => {
    expect(normalizeAccent('#8B7CF6')).toBe('#8b7cf6');
    expect(normalizeAccent('#abc')).toBe('#aabbcc');
    expect(normalizeAccent('  #4F8A8B  ')).toBe('#4f8a8b');
  });

  it('maps absent or invalid input to no override instead of throwing', () => {
    expect(normalizeAccent('')).toBeNull();
    expect(normalizeAccent('   ')).toBeNull();
    expect(normalizeAccent('red')).toBeNull();
    expect(normalizeAccent('#12345')).toBeNull();
    expect(normalizeAccent('#1234567')).toBeNull();
    expect(normalizeAccent('123456')).toBeNull(); // missing '#'
    expect(normalizeAccent('#12 456')).toBeNull();
    expect(normalizeAccent('rgb(1,2,3)')).toBeNull();
    expect(normalizeAccent(42)).toBeNull();
    expect(normalizeAccent(null)).toBeNull();
    expect(normalizeAccent(undefined)).toBeNull();
    expect(normalizeAccent({ hex: '#8b7cf6' })).toBeNull();
  });
});

describe('normalizeTheme', () => {
  it('reads a saved {preset, accent} pair defensively', () => {
    expect(normalizeTheme({ preset: 'paper', accent: '#ABC' })).toEqual({ preset: 'paper', accent: '#aabbcc' });
    expect(normalizeTheme({ preset: 'nope', accent: 'nope' })).toEqual({ preset: 'host', accent: null });
    expect(normalizeTheme(undefined)).toEqual({ preset: 'host', accent: null });
    expect(normalizeTheme('paper')).toEqual({ preset: 'host', accent: null });
  });
});

describe('applyTheme', () => {
  it('writes nothing at all in the default host mode with no accent', () => {
    const el = document.createElement('div');
    applyTheme(el, { preset: 'host', accent: null });
    expect(el.hasAttribute(ARK_THEME_ATTRIBUTE)).toBe(false);
    expect(el.getAttribute('style')).toBeNull();
    expect(inlineVars(el)).toEqual([]);
  });

  it('marks each non-host preset with the container attribute and no inline variables', () => {
    for (const preset of ['neutral', 'paper', 'contrast'] as const) {
      const el = document.createElement('div');
      applyTheme(el, { preset, accent: null });
      expect(el.getAttribute(ARK_THEME_ATTRIBUTE)).toBe(preset);
      expect(inlineVars(el)).toEqual([]);
    }
  });

  it('applies a valid accent as one inline --ark-accent override', () => {
    const el = document.createElement('div');
    applyTheme(el, { preset: 'neutral', accent: '#8B7CF6' });
    expect(el.getAttribute(ARK_THEME_ATTRIBUTE)).toBe('neutral');
    expect(el.style.getPropertyValue('--ark-accent')).toBe('#8b7cf6');
    expect(inlineVars(el)).toEqual(['--ark-accent']);
  });

  it('lets a host preset carry a lone accent override without touching anything else', () => {
    const el = document.createElement('div');
    applyTheme(el, { preset: 'host', accent: '#abc' });
    expect(el.hasAttribute(ARK_THEME_ATTRIBUTE)).toBe(false);
    expect(el.style.getPropertyValue('--ark-accent')).toBe('#aabbcc');
  });

  it('ignores invalid accents instead of writing a broken value', () => {
    const el = document.createElement('div');
    applyTheme(el, { preset: 'paper', accent: 'url(javascript:alert(1))' as unknown as string });
    expect(el.getAttribute(ARK_THEME_ATTRIBUTE)).toBe('paper');
    expect(inlineVars(el)).toEqual([]);
  });

  it('never throws on garbage input, falling back to host with no override', () => {
    const el = document.createElement('div');
    expect(() => applyTheme(el, { preset: 'x' as never, accent: 7 as never })).not.toThrow();
    expect(el.hasAttribute(ARK_THEME_ATTRIBUTE)).toBe(false);
    expect(inlineVars(el)).toEqual([]);
  });

  it('switching presets and resetting the accent leaves no stale inline style', () => {
    const el = document.createElement('div');
    applyTheme(el, { preset: 'neutral', accent: '#8b7cf6' });
    applyTheme(el, { preset: 'host', accent: null });
    expect(el.hasAttribute(ARK_THEME_ATTRIBUTE)).toBe(false);
    expect(inlineVars(el)).toEqual([]);
    // jsdom keeps an inert empty style attribute after removeProperty; the contract is
    // "no inline --ark-* variables", which is what matters for the host.
    expect(el.getAttribute('style') ?? '').toBe('');
  });

  it('switching presets swaps the attribute without leftovers from the previous preset', () => {
    const el = document.createElement('div');
    applyTheme(el, { preset: 'paper', accent: null });
    applyTheme(el, { preset: 'contrast', accent: null });
    expect(el.getAttribute(ARK_THEME_ATTRIBUTE)).toBe('contrast');
  });

  it('is idempotent: re-applying the same theme changes nothing', () => {
    const el = document.createElement('div');
    const once = () => applyTheme(el, { preset: 'paper', accent: '#4f8a8b' });
    once();
    const snapshot = el.outerHTML;
    once();
    expect(el.outerHTML).toBe(snapshot);
  });
});
