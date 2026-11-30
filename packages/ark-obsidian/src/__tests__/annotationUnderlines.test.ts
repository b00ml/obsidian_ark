import { describe, expect, it } from 'vitest';
import {
  AnnotationUnderlineStore,
  UNDERLINE_CLASS,
  UNDERLINE_TAGS,
  annotationUnderlines,
  tagClass,
  type UnderlineCandidate,
} from '../annotationUnderlines';

/**
 * The rules behind the inline underlines, with no editor in the room.
 *
 * jsdom cannot render a CodeMirror decoration (and the real editor's own measurement needs layout
 * jsdom does not do), so the decision "should this remark get a line, and where" is kept a pure
 * function over line numbers. That is the half a unit test *can* pin honestly; the painting itself
 * is verified in a real editor by the DESIGN.md browser pass.
 */

const OPEN: UnderlineCandidate = {
  id: 'a-1',
  tag: 'delete',
  status: 'open',
  line_range: [2, 2],
  drifted: false,
};

describe('annotationUnderlines', () => {
  it('turns a valid range into a line range on the base class plus its intent class', () => {
    const [line] = annotationUnderlines([OPEN], 10);

    expect(line).toEqual({
      id: 'a-1',
      tag: 'delete',
      startLine: 2,
      endLine: 2,
      className: `${UNDERLINE_CLASS} ark-ann-tag-delete`,
    });
  });

  it('accepts a range whose endpoints are the first and last line of the document', () => {
    const underlines = annotationUnderlines(
      [
        { ...OPEN, id: 'first', line_range: [1, 1] },
        { ...OPEN, id: 'last', line_range: [10, 10] },
        { ...OPEN, id: 'all', line_range: [1, 10] },
      ],
      10,
    );

    expect(underlines.map((line) => [line.id, line.startLine, line.endLine])).toEqual([
      ['first', 1, 1],
      ['last', 10, 10],
      ['all', 1, 10],
    ]);
  });

  it('skips every range the document cannot hold instead of clamping it', () => {
    // Each of these is a stale answer: the note changed after the server read it. Clamping would
    // underline a passage the remark was never about, which is the failure this rule exists for.
    const underlines = annotationUnderlines(
      [
        { ...OPEN, id: 'past-end', line_range: [11, 12] },
        { ...OPEN, id: 'starts-past-end', line_range: [11, 11] },
        { ...OPEN, id: 'inverted', line_range: [5, 3] },
        { ...OPEN, id: 'zero-line', line_range: [0, 2] },
        { ...OPEN, id: 'negative', line_range: [-1, 2] },
        { ...OPEN, id: 'fractional', line_range: [1.5, 2] },
        { ...OPEN, id: 'single-number', line_range: [3] },
        { ...OPEN, id: 'three-numbers', line_range: [1, 2, 3] },
        { ...OPEN, id: 'null', line_range: null },
        { ...OPEN, id: 'absent', line_range: undefined },
      ],
      10,
    );

    expect(underlines).toEqual([]);
  });

  it('draws nothing for a drifted remark, even when a range came back', () => {
    const underlines = annotationUnderlines(
      [{ ...OPEN, drifted: true }, { ...OPEN, id: 'a-2', drifted: false }],
      10,
    );

    expect(underlines.map((line) => line.id)).toEqual(['a-2']);
  });

  it('draws nothing for a resolved remark', () => {
    const underlines = annotationUnderlines([{ ...OPEN, status: 'resolved' }], 10);

    expect(underlines).toEqual([]);
  });

  it('gives each of the five intents its own style class', () => {
    const underlines = annotationUnderlines(
      UNDERLINE_TAGS.map((tag, index) => ({ ...OPEN, id: tag, tag, line_range: [index + 1, index + 1] })),
      10,
    );

    expect(underlines.map((line) => line.className)).toEqual(
      UNDERLINE_TAGS.map((tag) => `${UNDERLINE_CLASS} ${tagClass(tag)}`),
    );
    expect(new Set(underlines.map((line) => line.className)).size).toBe(UNDERLINE_TAGS.length);
  });

  it('styles an unknown tag as 想法 rather than emitting a class with no rule', () => {
    const [line] = annotationUnderlines([{ ...OPEN, tag: 'invented-later' }], 10);

    expect(line.tag).toBe('idea');
    expect(line.className).toBe(`${UNDERLINE_CLASS} ark-ann-tag-idea`);
  });
});

describe('AnnotationUnderlineStore', () => {
  it('holds the note and its remarks together and tells every listener once', () => {
    const store = new AnnotationUnderlineStore();
    const heard: number[] = [];
    store.subscribe(() => heard.push(store.candidates.length));

    store.set('笔记/长文.md', [OPEN]);
    store.set('笔记/长文.md', [OPEN, { ...OPEN, id: 'a-2' }]);
    store.clear();

    expect(heard).toEqual([1, 2, 0]);
    expect(store.notePath).toBeNull();
    expect(store.candidates).toEqual([]);
  });

  it('stops notifying a listener that detached — the residue rule, stated as a unit', () => {
    const store = new AnnotationUnderlineStore();
    let heard = 0;
    const detach = store.subscribe(() => (heard += 1));

    store.set('笔记/长文.md', [OPEN]);
    detach();
    store.set('笔记/长文.md', []);

    expect(heard).toBe(1);
    expect(store.listenerCount).toBe(0);
  });

  it('paints nothing once cleared, so switching notes leaves no stale ranges behind', () => {
    const store = new AnnotationUnderlineStore();
    store.set('笔记/长文.md', [OPEN]);
    expect(annotationUnderlines(store.candidates, 10)).toHaveLength(1);

    store.set('笔记/另一篇.md', []);

    expect(store.notePath).toBe('笔记/另一篇.md');
    expect(annotationUnderlines(store.candidates, 10)).toEqual([]);
  });
});
