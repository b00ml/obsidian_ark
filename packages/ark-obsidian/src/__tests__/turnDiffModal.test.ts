import { JSDOM } from 'jsdom';
import { describe, expect, it, vi } from 'vitest';
import { turnDiffFromHistory, turnDiffInput } from '../turnDiffModal';

/**
 * `查看双栏 Diff`'s data half: which diff is this turn's, and whether there is anything to show.
 *
 * The modal shell (`TurnDiffModal`) needs Obsidian's `Modal` and real layout, so it is checked in
 * a browser pass; the two decisions that can silently show the *wrong* diff are pure and are pinned
 * here — finding the commit, and refusing to render an empty comparison as if it were a change.
 */

vi.stubGlobal('document', new JSDOM('<!doctype html><html><body></body></html>').window.document);

const RECEIPT = [
  'aaaaaaaa\t2026-11-30\tark(ark-agent): 按批注改稿',
  'diff --git a/笔记/长文.md b/笔记/长文.md',
  'index 111..222 100644',
  '--- a/笔记/长文.md',
  '+++ b/笔记/长文.md',
  '@@ -5,3 +5,2 @@',
  ' ## 小节',
  ' ',
  '-需要删减的句子。',
  'bbbbbbbb\t2026-11-29\tark(ark-agent): 另一轮',
  'diff --git a/笔记/别的.md b/笔记/别的.md',
  '--- a/笔记/别的.md',
  '+++ b/笔记/别的.md',
  '@@ -1 +1 @@',
  '-旧',
  '+新',
].join('\n');

describe('turnDiffFromHistory', () => {
  it('picks the row whose short sha is this turn’s commit', () => {
    const diff = turnDiffFromHistory(RECEIPT, 'aaaaaaaa99999999');

    expect(diff).toContain('-需要删减的句子。');
    expect(diff).not.toContain('笔记/别的.md');
  });

  it('answers null rather than another commit’s diff', () => {
    expect(turnDiffFromHistory(RECEIPT, 'ffffffff0000')).toBeNull();
    expect(turnDiffFromHistory('', 'aaaaaaaa99999999')).toBeNull();
  });
});

describe('turnDiffInput', () => {
  it('hands the unified diff to the shared view', () => {
    const input = turnDiffInput(turnDiffFromHistory(RECEIPT, 'aaaaaaaa99999999'));
    expect(input).not.toBeNull();
    expect('diff' in (input ?? {})).toBe(true);
  });

  it('refuses to present a diff with nothing in it as a change', () => {
    // A commit that touched only a file the diff reader cannot parse is not "no change" — but an
    // empty comparison drawn as a diff would tell the user the turn changed nothing.
    expect(turnDiffInput('')).toBeNull();
    expect(turnDiffInput(null)).toBeNull();
  });
});
