import { describe, expect, it } from 'vitest';
import { collectWorkbenchFocus, type WorkbenchDeps } from '../workbenchFocus';

const deps = (over: Partial<WorkbenchDeps>): WorkbenchDeps => ({
  activePath: null,
  visibleRange: null,
  selection: null,
  openAnnotationsCount: undefined,
  ...over,
});

describe('collectWorkbenchFocus', () => {
  it('carries the second round focus with no residue from the first', () => {
    const first = collectWorkbenchFocus(
      deps({ activePath: '笔记/方案A.md', visibleRange: [3, 7], selection: '第一轮的选区' }),
      []
    );
    expect(first).toEqual({
      active_note: { path: '笔记/方案A.md', visible_range: [3, 7], selection: '第一轮的选区' },
    });

    // The user switched to another note (and to a different selection) before the next send.
    const second = collectWorkbenchFocus(
      deps({ activePath: '笔记/方案B.md', visibleRange: [10, 20], selection: '第二轮的选区' }),
      []
    );
    expect(second).toEqual({
      active_note: { path: '笔记/方案B.md', visible_range: [10, 20], selection: '第二轮的选区' },
    });
    const wire = JSON.stringify(second);
    expect(wire).not.toContain('方案A.md');
    expect(wire).not.toContain('第一轮的选区');
    expect(wire).not.toContain('visible_range":[3');
  });

  it('re-reads the focus fresh at every send: a closed note leaves nothing behind', () => {
    // First round had a note; second round the user closed it (no editor, no file).
    const afterClose = collectWorkbenchFocus(deps({}), []);
    expect(afterClose).toBeUndefined();
  });

  it('sends the note without a range or selection when the editor offers none', () => {
    const focus = collectWorkbenchFocus(deps({ activePath: '笔记/只有路径.md' }), []);
    expect(focus).toEqual({ active_note: { path: '笔记/只有路径.md' } });
  });

  it('keeps attachments riding the same focus, copied, next to the note', () => {
    const attachments = [{ kind: 'collect', id: 'c-1', path: '收件箱/采集/a.md', title: '条目', snippet: '摘录' }];
    const focus = collectWorkbenchFocus(
      deps({ activePath: '笔记/A.md', visibleRange: [1, 2], selection: '选区' }),
      attachments
    );
    expect(focus).toEqual({
      active_note: { path: '笔记/A.md', visible_range: [1, 2], selection: '选区' },
      attachments: [{ kind: 'collect', id: 'c-1', path: '收件箱/采集/a.md', title: '条目', snippet: '摘录' }],
    });
    // The caller's list is copied, so clearing it later cannot rewrite the sent request.
    attachments.length = 0;
    expect(focus?.attachments).toHaveLength(1);
  });

  it('carries the note’s unresolved annotation count, so the agent knows there is work left', () => {
    const wire = collectWorkbenchFocus(
      deps({ activePath: '笔记/A.md', openAnnotationsCount: 3 }),
      []
    );
    expect(wire?.active_note?.open_annotations_count).toBe(3);
    // The field is *on* the wire (this test used to assert the opposite, when Ark had no
    // annotation system to fill it from).
    expect(JSON.stringify(wire)).toContain('open_annotations_count');
  });

  it('omits the count when the shell has no tally for the note', () => {
    // An absent count is not `0`: `- 未解决批注：0 条` would tell the agent the review is done.
    const wire = collectWorkbenchFocus(deps({ activePath: '笔记/A.md' }), []);
    expect(wire).toEqual({ active_note: { path: '笔记/A.md' } });
    expect(JSON.stringify(wire)).not.toContain('open_annotations_count');
  });

  it('sends 0 when the note is open and every remark is resolved', () => {
    // Here the shell *did* look: the note has no open remarks, and saying so is the fact.
    const wire = collectWorkbenchFocus(
      deps({ activePath: '笔记/A.md', openAnnotationsCount: 0 }),
      []
    );
    expect(wire?.active_note?.open_annotations_count).toBe(0);
  });

  it('refuses a count that is not a non-negative integer', () => {
    for (const bad of [-1, 1.5, Number.NaN, Number.POSITIVE_INFINITY]) {
      const wire = collectWorkbenchFocus(
        deps({ activePath: '笔记/A.md', openAnnotationsCount: bad }),
        []
      );
      expect(JSON.stringify(wire)).not.toContain('open_annotations_count');
    }
  });

  it('keeps the note’s own count and no previous note’s after a switch', () => {
    const first = collectWorkbenchFocus(
      deps({ activePath: '笔记/方案A.md', openAnnotationsCount: 4 }),
      []
    );
    expect(first?.active_note?.open_annotations_count).toBe(4);

    // The user switched notes; the shell re-reads the cache, which has nothing for the new path.
    const second = collectWorkbenchFocus(
      deps({ activePath: '笔记/方案B.md', openAnnotationsCount: 0 }),
      []
    );
    expect(second?.active_note).toEqual({ path: '笔记/方案B.md', open_annotations_count: 0 });
    expect(JSON.stringify(second)).not.toContain('方案A.md');
  });
});
