import { describe, expect, it } from 'vitest';
import { recognizeNotePaths } from '../notePath';

describe('recognizeNotePaths', () => {
  it('returns the text as-is when no files match', () => {
    const result = recognizeNotePaths('See notes/a.md', ['notes/b.md']);
    expect(result).toEqual([{ text: 'See notes/a.md' }]);
  });

  it('marks a matching path as clickable', () => {
    const result = recognizeNotePaths('See notes/a.md', ['notes/a.md']);
    expect(result).toEqual([
      { text: 'See ' },
      { text: 'notes/a.md', path: 'notes/a.md' },
    ]);
  });

  it('handles multiple paths in one text', () => {
    const text = 'Read notes/a.md and notes/b.md';
    const result = recognizeNotePaths(text, ['notes/a.md', 'notes/b.md']);
    expect(result).toEqual([
      { text: 'Read ' },
      { text: 'notes/a.md', path: 'notes/a.md' },
      { text: ' and ' },
      { text: 'notes/b.md', path: 'notes/b.md' },
    ]);
  });

  it('matches paths with spaces', () => {
    const result = recognizeNotePaths('Check meeting notes.md', ['meeting notes.md']);
    expect(result).toEqual([
      { text: 'Check ' },
      { text: 'meeting notes.md', path: 'meeting notes.md' },
    ]);
  });

  it('matches paths with Chinese characters', () => {
    const result = recognizeNotePaths('参见 笔记/日志.md', ['笔记/日志.md']);
    expect(result).toEqual([
      { text: '参见 ' },
      { text: '笔记/日志.md', path: '笔记/日志.md' },
    ]);
  });

  it('prefers longer matches', () => {
    const text = 'See a/b/c.md';
    const result = recognizeNotePaths(text, ['a/b/c.md', 'b/c.md', 'c.md']);
    expect(result).toEqual([
      { text: 'See ' },
      { text: 'a/b/c.md', path: 'a/b/c.md' },
    ]);
  });

  it('handles adjacent paths', () => {
    const result = recognizeNotePaths('a.mdb.md', ['a.md', 'b.md']);
    expect(result).toEqual([
      { text: 'a.md', path: 'a.md' },
      { text: 'b.md', path: 'b.md' },
    ]);
  });

  it('returns the text as-is when file list is empty', () => {
    const result = recognizeNotePaths('notes/a.md', []);
    expect(result).toEqual([{ text: 'notes/a.md' }]);
  });

  it('returns the text as-is when text is empty', () => {
    const result = recognizeNotePaths('', ['notes/a.md']);
    expect(result).toEqual([{ text: '' }]);
  });
});
