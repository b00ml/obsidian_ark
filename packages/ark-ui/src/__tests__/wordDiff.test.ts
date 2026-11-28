import { describe, expect, it } from 'vitest';
import { diffWords, tokenizeWords } from '../splitDiff/wordDiff';

describe('tokenizeWords', () => {
  it('keeps Latin words whole and splits on whitespace', () => {
    expect(tokenizeWords('hello world').map((t) => t.text)).toEqual(['hello', ' ', 'world']);
  });

  it('splits every CJK ideograph into its own token', () => {
    expect(tokenizeWords('中文测试').map((t) => t.text)).toEqual(['中', '文', '测', '试']);
  });

  it('groups contiguous punctuation into one run', () => {
    expect(tokenizeWords('……！！').map((t) => t.text)).toEqual(['……！！']);
    expect(tokenizeWords('end. Next').map((t) => t.text)).toEqual(['end', '.', ' ', 'Next']);
  });

  it('treats mixed CJK, Latin and punctuation as separate tokens', () => {
    expect(tokenizeWords('用Git提交note！').map((t) => t.text)).toEqual([
      '用',
      'Git',
      '提',
      '交',
      'note',
      '！',
    ]);
  });
});

describe('diffWords (CJK + Latin word-level)', () => {
  it('highlights only the two edited Chinese characters, not the whole sentence', () => {
    // 「今天天气很好」→「今天气很好」 is a two-char edit inside an otherwise identical line.
    const { old: oldSegs, new: newSegs } = diffWords('今天天气很好，适合写笔记', '今天气很好，适合写笔记');
    const removed = oldSegs.filter((s) => s.kind === 'del').map((s) => s.text).join('');
    const added = newSegs.filter((s) => s.kind === 'add').map((s) => s.text).join('');
    expect(removed).toBe('天');
    expect(added).toBe('');
    // Everything else is untouched — the segment list carries the full original text.
    expect(oldSegs.map((s) => s.text).join('')).toBe('今天天气很好，适合写笔记');
    expect(newSegs.map((s) => s.text).join('')).toBe('今天气很好，适合写笔记');
  });

  it('highlights edited English words at word granularity', () => {
    const { old: oldSegs, new: newSegs } = diffWords('the quick brown fox', 'the quick red fox');
    const removed = oldSegs.filter((s) => s.kind === 'del').map((s) => s.text).join('').trim();
    const added = newSegs.filter((s) => s.kind === 'add').map((s) => s.text).join('').trim();
    expect(removed).toBe('brown');
    expect(added).toBe('red');
  });

  it('handles a mixed CJK/Latin partial edit in one line', () => {
    // Only 「优化」→「重构」 and 「速度」→「性能」 change; 'API' and the rest stay.
    const { old: oldSegs, new: newSegs } = diffWords(
      '优化API的请求速度',
      '重构API的请求性能',
    );
    const removed = oldSegs.filter((s) => s.kind === 'del').map((s) => s.text).join('');
    const added = newSegs.filter((s) => s.kind === 'add').map((s) => s.text).join('');
    expect(removed).toBe('优化速度');
    expect(added).toBe('重构性能');
    expect(oldSegs.map((s) => s.text).join('')).toBe('优化API的请求速度');
    expect(newSegs.map((s) => s.text).join('')).toBe('重构API的请求性能');
  });

  it('reports a fully rewritten line as one del + one add', () => {
    const { old: oldSegs, new: newSegs } = diffWords('完全不同', 'totally different');
    expect(oldSegs.map((s) => s.kind)).toEqual(['del']);
    expect(newSegs.map((s) => s.kind)).toEqual(['add']);
  });

  it('returns identical single same-segments for equal input', () => {
    const { old: oldSegs, new: newSegs } = diffWords('一样的内容', '一样的内容');
    expect(oldSegs).toEqual([{ text: '一样的内容', kind: 'same' }]);
    expect(newSegs).toEqual([{ text: '一样的内容', kind: 'same' }]);
  });

  it('treats empty input as all-deleted / all-added', () => {
    expect(diffWords('', '新增内容').new).toEqual([{ text: '新增内容', kind: 'add' }]);
    expect(diffWords('删除的内容', '').old).toEqual([{ text: '删除的内容', kind: 'del' }]);
  });
});
