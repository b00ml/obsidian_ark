import { describe, expect, it } from 'vitest';
import {
  UNKNOWN_VIA,
  channelOptions,
  downgradeSummary,
  filterByChannel,
  groupByStatus,
  parseMemoryHits,
  pairReplacements,
  type MemoryEntry,
} from '../memoryModel';

const file = (fields: Record<string, string>, body: string) =>
  `---\n${Object.entries(fields)
    .map(([k, v]) => `${k}: ${/[^\w.:+-]/.test(v) ? JSON.stringify(v) : v}`)
    .join('\n')}\n---\n${body}\n`;

const hit = (id: string, status: string, extra: Record<string, string> = {}, body = `body ${id}`, via?: string) => ({
  id,
  kind: 'preference',
  status,
  updated: '2026-01-01T00:00:00.000+00:00',
  content: file({ id, kind: 'preference', status, updated: '2026-01-01T00:00:00.000+00:00', ...extra }, body),
  confirmed_via: via ?? null,
});

const entry = (id: string, status: 'inferred' | 'confirmed', via: string | null, extra: Partial<MemoryEntry> = {}): MemoryEntry => ({
  id, kind: 'k', status, updated: '', text: id, quote: '', source: '', confirmedVia: via, supersedes: '', ...extra,
});

describe('parseMemoryHits', () => {
  it('reads a JSON array of hits', () => {
    const entries = parseMemoryHits(JSON.stringify([hit('m-20260101-aaaa', 'inferred', { quote: '我喜欢茶', source: 'notes/a.md' })]));
    expect(entries).toHaveLength(1);
    expect(entries[0]).toMatchObject({ id: 'm-20260101-aaaa', status: 'inferred', text: 'body m-20260101-aaaa', quote: '我喜欢茶', source: 'notes/a.md', confirmedVia: null });
  });

  it('reads one JSON object per block, as the MCP client joins them', () => {
    const text = [hit('m-20260101-aaaa', 'inferred'), hit('m-20260101-bbbb', 'confirmed', {}, 'x', 'obsidian')]
      .map((h) => JSON.stringify(h, null, 2))
      .join('\n');
    const entries = parseMemoryHits(text);
    expect(entries.map((e) => e.id)).toEqual(['m-20260101-aaaa', 'm-20260101-bbbb']);
    expect(entries[1].confirmedVia).toBe('obsidian');
  });

  it('reads supersedes and treats a missing confirmed_via as null', () => {
    const [e] = parseMemoryHits(JSON.stringify([hit('m-20260101-aaaa', 'inferred', { supersedes: 'm-20250101-zzzz' })]));
    expect(e.supersedes).toBe('m-20250101-zzzz');
    expect(e.confirmedVia).toBeNull();
  });

  it('skips hits whose content cannot be read, and tolerates an empty result', () => {
    expect(parseMemoryHits('')).toEqual([]);
    expect(parseMemoryHits('[]')).toEqual([]);
    expect(parseMemoryHits(JSON.stringify([{ ...hit('m-20260101-aaaa', 'inferred'), content: 'no frontmatter' }]))).toEqual([]);
  });
});

describe('groupByStatus', () => {
  it('splits inferred from confirmed, keeping order', () => {
    const a = entry('a', 'inferred', null);
    const b = entry('b', 'confirmed', 'obsidian');
    const c = entry('c', 'inferred', null);
    expect(groupByStatus([a, b, c])).toEqual({ inferred: [a, c], confirmed: [b] });
  });
});

describe('channels', () => {
  const list = [
    entry('a', 'confirmed', 'obsidian'),
    entry('b', 'confirmed', null),
    entry('c', 'confirmed', 'claude-code'),
    entry('d', 'inferred', null),
  ];

  it('lists channels of confirmed entries, with unknown last', () => {
    expect(channelOptions(list)).toEqual(['claude-code', 'obsidian', UNKNOWN_VIA]);
  });

  it('shows no unknown option when every confirmed entry has a channel', () => {
    expect(channelOptions([list[0]])).toEqual(['obsidian']);
  });

  it('filters by channel; unknown matches confirmed entries without one', () => {
    expect(filterByChannel(list, 'obsidian').map((e) => e.id)).toEqual(['a']);
    expect(filterByChannel(list, UNKNOWN_VIA).map((e) => e.id)).toEqual(['b']);
  });

  it('keeps everything for an empty channel and drops inferred entries when a channel is chosen', () => {
    expect(filterByChannel(list, '')).toEqual(list);
    expect(filterByChannel(list, 'claude-code').map((e) => e.id)).toEqual(['c']);
  });
});

describe('pairReplacements', () => {
  it('pairs a candidate with the entry it supersedes', () => {
    const old = entry('old', 'confirmed', 'obsidian');
    const cand = entry('cand', 'inferred', null, { supersedes: 'old' });
    expect(pairReplacements([cand, old])).toEqual(new Map([['cand', old]]));
  });

  it('leaves a candidate unpaired when the old entry is not in the list', () => {
    const cand = entry('cand', 'inferred', null, { supersedes: 'gone' });
    expect(pairReplacements([cand]).has('cand')).toBe(false);
  });
});

describe('downgradeSummary', () => {
  it('reports successes and failures', () => {
    const text = downgradeSummary([
      { id: 'a', ok: true, message: 'edited a' },
      { id: 'b', ok: false, message: 'nothing to change in b' },
      { id: 'c', ok: true, message: 'edited c' },
    ]);
    expect(text).toContain('2 downgraded');
    expect(text).toContain('1 failed');
    expect(text).toContain('b: nothing to change in b');
  });

  it('omits the failure part when all succeed', () => {
    expect(downgradeSummary([{ id: 'a', ok: true, message: '' }])).toBe('1 downgraded to inferred.');
  });
});
