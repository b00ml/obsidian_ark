import { describe, expect, it } from 'vitest';
import { emptyFilter, historyArgs, sourceOptions, undoArgs } from '../historyFilter';
import type { HistoryEntry } from '../historyLineParser';

const entry = (sha: string, source: string): HistoryEntry => ({
  sha,
  date: '2025-05-29',
  subject: `ark(${source}): x`,
  source,
  summary: 'x',
});

describe('historyArgs', () => {
  it('sends no filters by default', () => {
    expect(historyArgs(emptyFilter())).toEqual({});
  });

  it('sends source and path when set, trimming whitespace', () => {
    expect(historyArgs({ source: 'ark-agent', path: ' notes/a.md ' })).toEqual({
      source: 'ark-agent',
      path: 'notes/a.md',
    });
  });

  it('omits blank fields and adds diff when expanding', () => {
    expect(historyArgs({ source: '  ', path: '' }, { diff: true })).toEqual({ diff: true });
  });
});

describe('sourceOptions', () => {
  it('lists each source once, sorted', () => {
    const entries = [entry('00000003', 'obsidian'), entry('00000002', 'ark-agent'), entry('00000001', 'obsidian')];
    expect(sourceOptions(entries)).toEqual(['ark-agent', 'obsidian']);
  });

  it('keeps the active source selectable when the list is empty', () => {
    expect(sourceOptions([], 'dsh')).toEqual(['dsh']);
  });
});

describe('undoArgs', () => {
  const list = [entry('cccccccc', 'a'), entry('bbbbbbbb', 'a'), entry('aaaaaaaa', 'a')];

  it('undoes one snapshot by commit', () => {
    expect(undoArgs(list, ['bbbbbbbb'], emptyFilter())).toEqual({ commit: 'bbbbbbbb' });
  });

  it('undoes a contiguous run as from (oldest) to (newest)', () => {
    expect(undoArgs(list, ['cccccccc', 'bbbbbbbb'], emptyFilter())).toEqual({ from: 'bbbbbbbb', to: 'cccccccc' });
  });

  it('refuses a selection with a gap', () => {
    expect(undoArgs(list, ['cccccccc', 'aaaaaaaa'], emptyFilter())).toBeNull();
  });

  it('refuses a range while a filter hides commits in between', () => {
    expect(undoArgs(list, ['cccccccc', 'bbbbbbbb'], { source: 'a', path: '' })).toBeNull();
  });

  it('still allows a single snapshot while filtered', () => {
    expect(undoArgs(list, ['bbbbbbbb'], { source: 'a', path: '' })).toEqual({ commit: 'bbbbbbbb' });
  });

  it('returns null for an empty selection', () => {
    expect(undoArgs(list, [], emptyFilter())).toBeNull();
  });
});
