import { describe, expect, it } from 'vitest';
import { formatWhen, sessionAge, sessionMeta, sessionTitle, shortTokens } from '../sessionText';
import type { SessionSummary } from '../chatClient';

function row(overrides: Partial<SessionSummary> = {}): SessionSummary {
  return {
    session_id: 'abc12345',
    title: '帮我整理收件箱',
    updated_at: '2026-11-16T18:35:09+08:00',
    turns: 3,
    tokens: 23304,
    ...overrides,
  };
}

describe('sessionText', () => {
  it('shows a date and a time, without the year or the zone', () => {
    expect(formatWhen('2026-11-16T08:05:00+08:00')).toBe('11-16 08:05');
  });

  it('falls back to the raw string when the date cannot be parsed', () => {
    expect(formatWhen('not a date at all')).toBe('not a date at al');
  });

  it('rounds tokens so the number reads at a glance', () => {
    expect(shortTokens(0)).toBe('0');
    expect(shortTokens(426)).toBe('426');
    expect(shortTokens(23304)).toBe('23.3k');
    expect(shortTokens(23000)).toBe('23k');
    expect(shortTokens(999999)).toBe('1000k');
  });

  it('summarises a row as how many turns and what it cost, without a clock', () => {
    expect(sessionMeta(row())).toBe('3 轮 · 23.3k tok');
  });

  it('leaves the cost out of a row that has not spent anything', () => {
    expect(sessionMeta(row({ tokens: 0 }))).toBe('3 轮');
  });

  it('keeps the date for a tooltip instead of the row', () => {
    expect(sessionAge(row())).toBe('上次更新 11-16 18:35');
  });

  it('gives an untitled conversation something to click', () => {
    expect(sessionTitle(row({ title: '' }))).toBe('未命名对话');
    expect(sessionTitle(row({ title: '   ' }))).toBe('未命名对话');
    expect(sessionTitle(row())).toBe('帮我整理收件箱');
  });
});
