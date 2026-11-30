import { describe, expect, it } from 'vitest';
import {
  REVISE_DIFF_LABEL,
  REVISE_UNDO_LABEL,
  diffOfCommit,
  reviseBubbleActions,
  shouldRefreshAnnotations,
} from '../reviseTurn';
import { parseHistory } from '../historyLineParser';

/**
 * A revision turn's bubble footer and its post-turn refresh, as pure rules.
 *
 * Both are decisions that only pay off when they are strict: a bar on a turn that committed
 * nothing offers two dead buttons, and a refresh on every ordinary question makes the 批注 tab
 * flicker. So these are checked without a DOM — the derived answer *is* the behaviour.
 */

describe('reviseBubbleActions', () => {
  it('offers both actions for a turn that committed a snapshot', () => {
    expect(reviseBubbleActions({ commit: 'abc12345def', files: 2 })).toEqual({
      commit: 'abc12345def',
      files: 2,
      diffLabel: REVISE_DIFF_LABEL,
      undoLabel: REVISE_UNDO_LABEL,
    });
  });

  it('offers nothing when the turn wrote nothing', () => {
    // `commit: null` is what the server sends for a turn with no writes.
    expect(reviseBubbleActions({ commit: null, files: 0 })).toBeNull();
    expect(reviseBubbleActions(null)).toBeNull();
    expect(reviseBubbleActions(undefined)).toBeNull();
  });

  it('offers nothing for a blank commit or an empty file count', () => {
    expect(reviseBubbleActions({ commit: '   ', files: 2 })).toBeNull();
    // A reported commit with 0 files would revert somebody else's work: the bar stays away.
    expect(reviseBubbleActions({ commit: 'abc12345', files: 0 })).toBeNull();
    expect(reviseBubbleActions({ commit: 'abc12345', files: -1 })).toBeNull();
    expect(reviseBubbleActions({ commit: 'abc12345', files: 1.5 })).toBeNull();
  });
});

describe('shouldRefreshAnnotations', () => {
  it('refreshes after a turn that committed a snapshot', () => {
    expect(shouldRefreshAnnotations({ committed: true, revision: false })).toBe(true);
  });

  it('refreshes after a revision turn even when it committed nothing', () => {
    // Every remark may have been judged "fine as it is": no snapshot, but the list is still stale.
    expect(shouldRefreshAnnotations({ committed: false, revision: true })).toBe(true);
  });

  it('does not refresh after an ordinary question', () => {
    expect(shouldRefreshAnnotations({ committed: false, revision: false })).toBe(false);
  });
});

describe('diffOfCommit', () => {
  const receipt = [
    'aaaaaaaa\t2026-11-30\tark(ark-agent): 改稿',
    'diff --git a/笔记/长文.md b/笔记/长文.md',
    '--- a/笔记/长文.md',
    '+++ b/笔记/长文.md',
    '@@ -5,3 +5,2 @@',
    '-需要删减的句子。',
    'bbbbbbbb\t2026-11-30\tark(ark-agent): 另一轮',
    'diff --git a/x.md b/x.md',
  ].join('\n');

  it('finds one commit by the 8-character prefix the history row carries', () => {
    const entries = parseHistory(receipt);
    const diff = diffOfCommit(entries, 'aaaaaaaaaaaa');
    expect(diff).toContain('-需要删减的句子。');
    expect(diff).not.toContain('x.md');
  });

  it('returns null for a commit outside the window instead of the nearest row', () => {
    // Not "the first one": a wrong diff shown as this turn's work is worse than an honest miss.
    expect(diffOfCommit(parseHistory(receipt), 'cccccccccccc')).toBeNull();
    expect(diffOfCommit(parseHistory(receipt), '')).toBeNull();
  });

  it('answers null when the matching row carried no diff', () => {
    expect(diffOfCommit([{ sha: 'dddddddd' }], 'ddddddddffff')).toBeNull();
  });
});
