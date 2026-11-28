import { JSDOM } from 'jsdom';
import { describe, expect, it } from 'vitest';
import {
  ALL_TIERS,
  TIER_LABELS,
  createTierSelector,
  parseTiers,
  tierChoiceExists,
  type Tier,
} from '../tiers';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;

describe('parseTiers', () => {
  it('reads the served tiers from a /v1/models response', () => {
    expect(parseTiers({ tiers: ['auto', 'chat', 'fast', 'deep'] })).toEqual([
      'auto',
      'chat',
      'fast',
      'deep',
    ]);
  });

  it('keeps auto and chat even when the server omits tier metadata', () => {
    expect(parseTiers({})).toEqual(['auto', 'chat']);
    expect(parseTiers(null)).toEqual(['auto', 'chat']);
  });

  it('drops unknown tier names instead of offering a dead option', () => {
    expect(parseTiers({ tiers: ['auto', 'chat', 'turbo'] })).toEqual(['auto', 'chat']);
  });
});

describe('tierChoiceExists', () => {
  it('is false when only auto and chat serve', () => {
    expect(tierChoiceExists(['auto', 'chat'])).toBe(false);
  });

  it('is true once fast or deep is configured', () => {
    expect(tierChoiceExists(['auto', 'chat', 'fast'])).toBe(true);
    expect(tierChoiceExists(['auto', 'chat', 'deep'])).toBe(true);
  });
});

describe('createTierSelector', () => {
  it('renders one option per served tier in the fixed order', () => {
    const select = createTierSelector(['auto', 'chat', 'fast', 'deep'], 'auto', () => {}, doc);
    expect([...select.options].map((o) => o.value)).toEqual(ALL_TIERS);
    expect([...select.options].map((o) => o.textContent)).toEqual([
      TIER_LABELS.auto,
      TIER_LABELS.chat,
      TIER_LABELS.fast,
      TIER_LABELS.deep,
    ]);
    expect(select.value).toBe('auto');
  });

  it('hides unserved tiers from the options', () => {
    const select = createTierSelector(['auto', 'chat'], 'auto', () => {}, doc);
    expect([...select.options].map((o) => o.value)).toEqual(['auto', 'chat']);
  });

  it('reports the picked tier through the change callback', () => {
    let picked: Tier | null = null;
    const select = createTierSelector(['auto', 'chat', 'deep'], 'auto', (tier) => {
      picked = tier;
    }, doc);
    select.value = 'deep';
    select.dispatchEvent(new dom.window.Event('change'));
    expect(picked).toBe('deep');
  });

  it('falls back to auto when the current tier is not served', () => {
    const select = createTierSelector(['auto', 'chat'], 'deep', () => {}, doc);
    expect(select.value).toBe('auto');
  });
});
