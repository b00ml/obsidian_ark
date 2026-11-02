import { describe, expect, it } from 'vitest';
import { parseHistory } from '../historyLineParser';

describe('parseHistory', () => {
  it('returns no entries for an empty result', () => {
    expect(parseHistory('')).toEqual([]);
  });

  it('parses a row into sha, date, source and summary', () => {
    const [entry] = parseHistory('a1b2c3d4\t2025-05-29\tark(claude-code): write notes/a.md');
    expect(entry).toEqual({
      sha: 'a1b2c3d4',
      date: '2025-05-29',
      subject: 'ark(claude-code): write notes/a.md',
      source: 'claude-code',
      summary: 'write notes/a.md',
      diff: undefined,
    });
  });

  it('keeps newest-first order across sources', () => {
    const text = [
      '00000003\t2025-05-29\tark(ark-agent): summarize notes/a.md',
      '00000002\t2025-05-28\tark(obsidian): confirm mem/x.md',
      '00000001\t2025-05-27\tark(unknown): undo 1234abcd (write a.md)',
    ].join('\n');
    expect(parseHistory(text).map((e) => [e.sha, e.source])).toEqual([
      ['00000003', 'ark-agent'],
      ['00000002', 'obsidian'],
      ['00000001', 'unknown'],
    ]);
  });

  it('attaches diff lines to the row above them', () => {
    const text = [
      'a1b2c3d4\t2025-05-29\tark(obsidian): write a.md',
      'diff --git a/a.md b/a.md',
      '--- a/a.md',
      '+++ b/a.md',
      '@@ -1 +1 @@',
      '-old',
      '+new',
      '',
      'e5f6a7b8\t2025-05-28\tark(obsidian): write b.md',
      'diff --git a/b.md b/b.md',
      '+x',
    ].join('\n');
    const entries = parseHistory(text);
    expect(entries).toHaveLength(2);
    expect(entries[0].diff).toBe('diff --git a/a.md b/a.md\n--- a/a.md\n+++ b/a.md\n@@ -1 +1 @@\n-old\n+new');
    expect(entries[1].diff).toBe('diff --git a/b.md b/b.md\n+x');
  });

  it('does not mistake a diff line for a row', () => {
    const text = ['a1b2c3d4\t2025-05-29\tark(x): w', '+a1b2c3d4\t2025-05-29\tark(y): fake'].join('\n');
    expect(parseHistory(text)).toHaveLength(1);
  });
});
