import { describe, expect, it } from 'vitest';
import { collectWorkbenchFocus, type WorkbenchDeps } from '../workbenchFocus';

const deps = (over: Partial<WorkbenchDeps>): WorkbenchDeps => ({
  activePath: null,
  visibleRange: null,
  selection: null,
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

  it('omits open_annotations_count: Ark has no annotation system to fill it from', () => {
    const wire = JSON.stringify(collectWorkbenchFocus(deps({ activePath: '笔记/A.md' }), []));
    expect(wire).not.toContain('open_annotations_count');
  });
});
