import { describe, expect, it } from 'vitest';
import { AnnotationOpenCounts } from '../annotationsCache';
import type { AnnotationListPayload } from '../annotationsClient';

/**
 * The one tally two surfaces read: the `批注` tab's badge and
 * `ark.workbench.active_note.open_annotations_count`.
 *
 * The rules that matter are all about *not* remembering wrongly: a single-note refresh must not
 * blank the other notes' tallies, a vault-wide answer replaces everything, and a miss reads as 0
 * rather than as a stale number from whatever note was in front before.
 */

const payload = (notePath: string | null, counts: Record<string, number>): AnnotationListPayload => ({
  note_path: notePath,
  content_hash: null,
  annotations: [],
  open_counts: counts,
});

describe('AnnotationOpenCounts', () => {
  it('reads a miss as 0, including for "no note open"', () => {
    const counts = new AnnotationOpenCounts();
    expect(counts.countFor('笔记/从未批注过.md')).toBe(0);
    expect(counts.countFor(null)).toBe(0);
  });

  it('takes one note’s tally from a single-note answer', () => {
    const counts = new AnnotationOpenCounts();
    counts.absorb(payload('笔记/A.md', { '笔记/A.md': 2 }));
    expect(counts.countFor('笔记/A.md')).toBe(2);
  });

  it('keeps the other notes’ tallies when one note is refreshed', () => {
    const counts = new AnnotationOpenCounts();
    counts.absorb(payload(null, { '笔记/A.md': 2, '笔记/B.md': 5 }));

    // The 当前页 filter refreshes A only; B must not be blanked by an answer that never asked.
    counts.absorb(payload('笔记/A.md', { '笔记/A.md': 1 }));

    expect(counts.countFor('笔记/A.md')).toBe(1);
    expect(counts.countFor('笔记/B.md')).toBe(5);
  });

  it('replaces everything with a vault-wide answer', () => {
    const counts = new AnnotationOpenCounts();
    counts.absorb(payload(null, { '笔记/A.md': 2 }));
    counts.absorb(payload(null, { '笔记/B.md': 3 }));

    expect(counts.countFor('笔记/A.md')).toBe(0);
    expect(counts.countFor('笔记/B.md')).toBe(3);
  });

  it('forgets a note whose last remark was resolved', () => {
    const counts = new AnnotationOpenCounts();
    counts.absorb(payload('笔记/A.md', { '笔记/A.md': 2 }));
    counts.absorb(payload('笔记/A.md', {}));

    expect(counts.countFor('笔记/A.md')).toBe(0);
    expect(counts.snapshot()).toEqual({});
  });

  it('counts a remark the selection bar just stored, before any reload', () => {
    const counts = new AnnotationOpenCounts();
    counts.increment('笔记/A.md');
    counts.increment('笔记/A.md');

    expect(counts.countFor('笔记/A.md')).toBe(2);
    // The tally for one note never leaks onto another.
    expect(counts.countFor('笔记/B.md')).toBe(0);
  });

  it('forgets everything when no note is open, so none of it can become stale', () => {
    const counts = new AnnotationOpenCounts();
    counts.absorb(payload(null, { '笔记/A.md': 4 }));
    counts.forget();

    expect(counts.countFor('笔记/A.md')).toBe(0);
    expect(counts.snapshot()).toEqual({});
  });

  it('hands out a copy, so a caller cannot rewrite the shared tallies', () => {
    const counts = new AnnotationOpenCounts();
    counts.absorb(payload(null, { '笔记/A.md': 4 }));

    const copy = counts.snapshot();
    copy['笔记/A.md'] = 99;

    expect(counts.countFor('笔记/A.md')).toBe(4);
  });
});
