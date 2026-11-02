import { describe, expect, it } from 'vitest';
import { parseUndoResult } from '../undoResultParser';

describe('parseUndoResult', () => {
  it('reads a single successful undo', () => {
    expect(parseUndoResult({ isError: false, text: 'undid a1b2c3d4 in 99887766' })).toEqual({
      kind: 'ok',
      undone: [{ sha: 'a1b2c3d4', newSha: '99887766' }],
    });
  });

  it('reads a range undo with one line per commit', () => {
    const text = 'undid cccccccc in 33333333\nundid bbbbbbbb in 22222222';
    expect(parseUndoResult({ isError: false, text })).toEqual({
      kind: 'ok',
      undone: [
        { sha: 'cccccccc', newSha: '33333333' },
        { sha: 'bbbbbbbb', newSha: '22222222' },
      ],
    });
  });

  it('lists every conflicting file', () => {
    const text =
      'undoing a1b2c3d4 conflicts with later edits in: notes/a.md, notes/b c.md. ' +
      'Nothing was overwritten; the vault is left mid-revert with both sides in those files. ' +
      'Resolve them and run `git revert --continue`, or `git revert --abort` to give up. ' +
      'Already undone: none. Not undone yet: none.';
    const result = parseUndoResult({ isError: true, text });
    expect(result).toEqual({
      kind: 'conflict',
      files: ['notes/a.md', 'notes/b c.md'],
      message: text,
    });
  });

  it('reports other tool errors with their message', () => {
    expect(parseUndoResult({ isError: true, text: 'not an Ark commit, refusing to undo: abcd1234 x' })).toEqual({
      kind: 'error',
      message: 'not an Ark commit, refusing to undo: abcd1234 x',
    });
  });
});
