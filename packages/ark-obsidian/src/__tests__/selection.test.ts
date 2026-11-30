import { describe, expect, it } from 'vitest';
import {
  ANCHOR_CONTEXT_CHARS,
  ATTACHMENT_SNIPPET_CHARS,
  anchorOf,
  attachmentSnippet,
  captureSelection,
  insertBelowText,
  selectionContext,
  selectionContextAt,
} from '../selection';

/**
 * 划词捕获: the rules that turn "the user selected this passage" into the four things the
 * surface needs — an anchor that can be relocated later, prompt context, an insertion point
 * below the paragraph, and a bounded snippet for the attachment chip.
 *
 * Everything here is a pure function of the note's text, so the tests are too. The one thing
 * they cannot prove is the host's behaviour (a real `Editor` really returning these positions);
 * that is the shell's contract with Obsidian, exercised in `selectionBar.test.ts` against a
 * two-method double.
 */

const NOTE = [
  '# 第一章',
  '',
  '第一段话开头，这一段有一点长。',
  '第一段话的第二行，仍然属于同一段。',
  '',
  '第二段话，这里有需要删减的句子。收尾。',
  '',
  '## 小节',
  '',
  '小节里的一段。',
].join('\n');

describe('selectionContext', () => {
  it('captures the passage with 32 characters of context either side and its heading', () => {
    // `第二段话，这里有需要删减的句子。收尾。` — 「需要删减的句子」 is at ch 8..15.
    const from = { line: 5, ch: 8 };
    const to = { line: 5, ch: 15 };
    const context = selectionContext(NOTE, from, to, '笔记/长文.md');

    expect(context).not.toBeNull();
    expect(context!.text).toBe('需要删减的句子');
    expect(context!.path).toBe('笔记/长文.md');
    // The anchor's context is the contract's 32 characters, not a round-ish guess.
    expect(context!.prefix).toHaveLength(ANCHOR_CONTEXT_CHARS);
    expect(context!.prefix.endsWith('第二段话，这里有')).toBe(true);
    expect(context!.suffix.startsWith('。收尾。')).toBe(true);
    expect(context!.heading).toBe('第一章');
    expect(context!.lineHint).toEqual([6, 6]);
  });

  it('reports the range replaceRange needs, in the note’s own coordinates', () => {
    const context = selectionContext(NOTE, { line: 5, ch: 8 }, { line: 5, ch: 15 }, 'a.md')!;
    expect(context.range).toEqual({ from: { line: 5, ch: 8 }, to: { line: 5, ch: 15 } });
    // The captured text is exactly what that range covers.
    const line = NOTE.split('\n')[5];
    expect(line.slice(context.range.from.ch, context.range.to.ch)).toBe('需要删减的句子');
  });

  it('puts 在下方插入 at the end of the selection’s paragraph, not at the selection', () => {
    // Selected in the middle of the first line of a two-line paragraph.
    const context = selectionContext(NOTE, { line: 2, ch: 3 }, { line: 2, ch: 8 }, 'a.md')!;
    expect(context.insertAt.line).toBe(3); // the paragraph's last line, not line 2
    expect(context.insertAt.ch).toBe(NOTE.split('\n')[3].length);
    // A blank line, then the suggestion: the spec's insertion is a new paragraph.
    expect(insertBelowText('改写稿')).toBe('\n\n改写稿');
  });

  it('keeps a list or a quote together: the paragraph is the blank-line-delimited block', () => {
    const doc = ['- 一条', '- 二条', '- 三条', '', '后文'].join('\n');
    const context = selectionContext(doc, { line: 0, ch: 2 }, { line: 0, ch: 4 }, 'a.md')!;
    expect(context.insertAt.line).toBe(2);
  });

  it('trims the edges so a re-wrapped line does not stop the anchor matching', () => {
    const doc = '前文 选中文字 后文';
    // `前文 ` is 3 characters, `选中文字` is 4, so 3..7 is the passage; a drag that overshoots
    // one space on each side is 3..8.
    const context = selectionContext(doc, { line: 0, ch: 3 }, { line: 0, ch: 8 }, 'a.md')!;
    expect(context.text).toBe('选中文字');
    expect(context.range.from).toEqual({ line: 0, ch: 3 });
    expect(context.range.to).toEqual({ line: 0, ch: 7 });
  });

  it('captures nothing for an empty, whitespace-only or reversed-then-empty range', () => {
    expect(selectionContext(NOTE, { line: 5, ch: 4 }, { line: 5, ch: 4 }, 'a.md')).toBeNull();
    expect(selectionContext(NOTE, { line: 4, ch: 0 }, { line: 4, ch: 0 }, 'a.md')).toBeNull();
    const blank = '第一行\n\n第三行';
    expect(selectionContext(blank, { line: 1, ch: 0 }, { line: 1, ch: 0 }, 'a.md')).toBeNull();
    expect(selectionContext('', { line: 0, ch: 0 }, { line: 0, ch: 3 }, 'a.md')).toBeNull();
  });

  it('accepts a backwards selection (dragged bottom-up) and normalizes it', () => {
    const forward = selectionContext(NOTE, { line: 5, ch: 4 }, { line: 5, ch: 14 }, 'a.md')!;
    const backward = selectionContext(NOTE, { line: 5, ch: 14 }, { line: 5, ch: 4 }, 'a.md')!;
    expect(backward.text).toBe(forward.text);
    expect(backward.range).toEqual(forward.range);
  });

  it('spans lines, and its line hint covers the passage only', () => {
    // From the start of the paragraph's first line into its second line (ch 0..7 = 第一段话的第二).
    const context = selectionContext(NOTE, { line: 2, ch: 0 }, { line: 3, ch: 7 }, 'a.md')!;
    expect(context.text).toContain('第一段话开头');
    expect(context.text).toContain('第一段话的第二');
    expect(context.lineHint).toEqual([3, 4]);
  });

  it('has no heading when the passage sits above every heading', () => {
    const doc = '没有标题的首段。\n\n# 之后的标题\n\n文字';
    const context = selectionContext(doc, { line: 0, ch: 0 }, { line: 0, ch: 7 }, 'a.md')!;
    expect(context.heading).toBeNull();
  });

  it('takes the nearest heading above, not the first one in the note', () => {
    const context = selectionContext(NOTE, { line: 9, ch: 0 }, { line: 9, ch: 5 }, 'a.md')!;
    expect(context.heading).toBe('小节');
  });

  it('bounds the prompt context so a huge note does not become one huge request', () => {
    const long = `${'前'.repeat(2000)}选中${'后'.repeat(2000)}`;
    const context = selectionContext(long, { line: 0, ch: 2000 }, { line: 0, ch: 2002 }, 'a.md')!;
    expect(context.contextBefore.length).toBeLessThanOrEqual(300);
    expect(context.contextAfter.length).toBeLessThanOrEqual(300);
    // ...while the anchor's own context stays at the contract's 32 characters.
    expect(context.prefix.length).toBe(32);
    expect(context.suffix.length).toBe(32);
  });

  it('clamps a position past the end of the note instead of throwing', () => {
    // A stale position (the note shrank under the selection) clamps to the note's last line
    // and captures what is actually there — never a throw, never a phantom range.
    const context = selectionContext(NOTE, { line: 999, ch: 0 }, { line: 999, ch: 5 }, 'a.md');
    expect(context).toBeNull(); // start == end after clamping: nothing to act on
  });
});

describe('captureSelection', () => {
  const editor = (anchor: { line: number; ch: number }, head: { line: number; ch: number }) => ({
    listSelections: () => [{ anchor, head }],
    getValue: () => NOTE,
  });

  it('reads the editor’s own selection, including a backwards drag', () => {
    expect(captureSelection(editor({ line: 5, ch: 15 }, { line: 5, ch: 8 }), 'a.md')?.text).toBe(
      '需要删减的句子',
    );
  });

  it('reports no selection for a collapsed caret', () => {
    expect(captureSelection(editor({ line: 2, ch: 2 }, { line: 2, ch: 2 }), 'a.md')).toBeNull();
  });

  it('reports no selection when the editor lists none', () => {
    expect(captureSelection({ listSelections: () => [], getValue: () => NOTE }, 'a.md')).toBeNull();
  });
});

describe('anchorOf', () => {
  it('keeps the four redundant facts and leaves the base hash to the server', () => {
    const context = selectionContext(NOTE, { line: 5, ch: 8 }, { line: 5, ch: 15 }, 'a.md')!;
    const anchor = anchorOf(context);
    expect(anchor).toEqual({
      exact: '需要删减的句子',
      prefix: context.prefix,
      suffix: context.suffix,
      heading: '第一章',
      line_hint: [6, 6],
      // The server computes the note's content hash; a host guess would only disagree with it.
      base_hash: '',
    });
    // The anchor is JSON-ready (the request body is JSON), so no undefined sneaks in.
    expect(JSON.parse(JSON.stringify(anchor))).toEqual(anchor);
  });
});

describe('selectionContextAt (Reading View)', () => {
  it('locates a rendered selection in the note’s source text', () => {
    const context = selectionContextAt(NOTE, '需要删减的句子', 'a.md');
    expect(context?.range).toEqual({ from: { line: 5, ch: 8 }, to: { line: 5, ch: 15 } });
  });

  it('refuses a passage that is not in the source, rather than storing an unplaceable anchor', () => {
    // Rendered text flattens emphasis: the DOM says this, the source says `**重点**`.
    expect(selectionContextAt('这里有**重点**两个字', '这里有重点两个字', 'a.md')).toBeNull();
  });

  it('ignores a whitespace-only rendered selection', () => {
    expect(selectionContextAt(NOTE, '   \n  ', 'a.md')).toBeNull();
  });
});

describe('attachmentSnippet', () => {
  it('flattens whitespace and keeps a short passage whole', () => {
    expect(attachmentSnippet('第一行\n  第二行')).toBe('第一行 第二行');
  });

  it('caps at the width the workbench block keeps, with a single ellipsis', () => {
    const snippet = attachmentSnippet('字'.repeat(500));
    expect(snippet).toHaveLength(ATTACHMENT_SNIPPET_CHARS);
    expect(snippet.endsWith('…')).toBe(true);
    // No trailing space before the ellipsis: the chip shows exactly what the agent reads.
    expect(snippet).toBe(`${'字'.repeat(ATTACHMENT_SNIPPET_CHARS - 1)}…`);
  });
});
