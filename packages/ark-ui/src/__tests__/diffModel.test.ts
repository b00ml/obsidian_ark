import { describe, expect, it } from 'vitest';
import { parseUnifiedDiff, type DiffCell } from '../splitDiff/diffModel';
import { diffStructuredFiles } from '../splitDiff/structuredDiff';

const cell = (kind: DiffCell['kind'], text: string): DiffCell => ({ kind, text });

const UNIFIED = [
  'diff --git a/notes/plan.md b/notes/plan.md',
  'index 8a9b..c0d1 100644',
  '--- a/notes/plan.md',
  '+++ b/notes/plan.md',
  '@@ -1,3 +1,3 @@',
  ' 标题',
  '-旧的第二行',
  '+新的第二行',
  ' 结尾',
  'diff --git a/notes/next.md b/notes/next.md',
  'index aa00..bb11 100644',
  '--- a/notes/next.md',
  '+++ b/notes/next.md',
  '@@ -1 +1 @@',
  '-只删不加',
  '+只删不加。',
].join('\n');

describe('parseUnifiedDiff', () => {
  it('groups a multi-file diff into per-file sections with hunks and paired rows', () => {
    const files = parseUnifiedDiff(UNIFIED);
    expect(files.map((f) => f.path)).toEqual(['notes/plan.md', 'notes/next.md']);
    expect(files[0].status).toBe('modified');
    expect(files[0].hunks).toHaveLength(1);
    const rows = files[0].hunks[0].rows;
    expect(rows).toEqual([
      { left: cell('context', '标题'), right: cell('context', '标题') },
      { left: cell('del', '旧的第二行'), right: cell('add', '新的第二行') },
      { left: cell('context', '结尾'), right: cell('context', '结尾') },
    ]);
    expect(files[0].hunks[0].header).toContain('@@');
  });

  it('pairs runs of deletions with runs of additions index-wise', () => {
    const diff = [
      'diff --git a/a.md b/a.md',
      '--- a/a.md',
      '+++ b/a.md',
      '@@ -1,4 +1,3 @@',
      '-删一',
      '-删二',
      '-删三',
      '+加一',
      '+加二',
    ].join('\n');
    const rows = parseUnifiedDiff(diff)[0].hunks[0].rows;
    expect(rows).toEqual([
      { left: cell('del', '删一'), right: cell('add', '加一') },
      { left: cell('del', '删二'), right: cell('add', '加二') },
      { left: cell('del', '删三'), right: null },
    ]);
  });

  it('recognises new files and deleted files', () => {
    const diff = [
      'diff --git a/fresh.md b/fresh.md',
      'new file mode 100644',
      '--- /dev/null',
      '+++ b/fresh.md',
      '@@ -0,0 +1 @@',
      '+第一行',
      'diff --git a/gone.md b/gone.md',
      'deleted file mode 100644',
      '--- a/gone.md',
      '+++ /dev/null',
      '@@ -1 +0,0 @@',
      '-告别的行',
    ].join('\n');
    const files = parseUnifiedDiff(diff);
    expect(files.map((f) => [f.path, f.status])).toEqual([
      ['fresh.md', 'added'],
      ['gone.md', 'deleted'],
    ]);
    expect(files[0].hunks[0].rows).toEqual([{ left: null, right: cell('add', '第一行') }]);
    expect(files[1].hunks[0].rows).toEqual([{ left: cell('del', '告别的行'), right: null }]);
  });

  it('returns an empty list for empty or non-diff text', () => {
    expect(parseUnifiedDiff('')).toEqual([]);
    expect(parseUnifiedDiff('(no changes)')).toEqual([]);
  });

  it('keeps an empty line body for bare + and - lines', () => {
    const diff = ['diff --git a/x b/x', '--- a/x', '+++ b/x', '@@ -1 +1 @@', '-', '+'].join('\n');
    expect(parseUnifiedDiff(diff)[0].hunks[0].rows).toEqual([
      { left: cell('del', ''), right: cell('add', '') },
    ]);
  });

  it('collects hunks without a file header into one synthetic section', () => {
    const diff = ['@@ -1,2 +1,2 @@', '-旧', '+新'].join('\n');
    const files = parseUnifiedDiff(diff);
    expect(files).toHaveLength(1);
    expect(files[0].hunks[0].rows).toEqual([
      { left: cell('del', '旧'), right: cell('add', '新') },
    ]);
  });
});

describe('diffStructuredFiles', () => {
  it('pairs before/after lines of one file with a modified status', () => {
    const files = diffStructuredFiles([
      { path: '日记.md', before: '第一段\n旧的一句\n第三段', after: '第一段\n新的一句\n第三段' },
    ]);
    expect(files).toEqual([
      {
        path: '日记.md',
        oldPath: null,
        status: 'modified',
        hunks: [
          {
            header: '',
            rows: [
              { left: cell('context', '第一段'), right: cell('context', '第一段') },
              { left: cell('del', '旧的一句'), right: cell('add', '新的一句') },
              { left: cell('context', '第三段'), right: cell('context', '第三段') },
            ],
          },
        ],
      },
    ]);
  });

  it('infers added and deleted files from empty sides', () => {
    const files = diffStructuredFiles([
      { path: '新建.md', after: '内容' },
      { path: '移除.md', before: '内容' },
    ]);
    expect(files.map((f) => f.status)).toEqual(['added', 'deleted']);
    expect(files[0].hunks[0].rows).toEqual([{ left: null, right: cell('add', '内容') }]);
    expect(files[1].hunks[0].rows).toEqual([{ left: cell('del', '内容'), right: null }]);
  });

  it('pairs several deleted and added lines inside one rewrite block', () => {
    const files = diffStructuredFiles([
      { path: 'x.md', before: '甲\n乙\n丙\n丁', after: '甲\n一\n二\n丁' },
    ]);
    expect(files[0].hunks[0].rows).toEqual([
      { left: cell('context', '甲'), right: cell('context', '甲') },
      { left: cell('del', '乙'), right: cell('add', '一') },
      { left: cell('del', '丙'), right: cell('add', '二') },
      { left: cell('context', '丁'), right: cell('context', '丁') },
    ]);
  });

  it('does not turn one trailing newline into a phantom empty line row', () => {
    const files = diffStructuredFiles([
      { path: '旧稿.md', before: '旧的对比方案。\n已废弃。\n' },
    ]);
    expect(files[0].hunks[0].rows).toEqual([{ left: cell('del', '旧的对比方案。'), right: null }, { left: cell('del', '已废弃。'), right: null }]);

    const rewritten = diffStructuredFiles([
      { path: '笔记.md', before: '旧的一行\n', after: '新的一行\n' },
    ]);
    expect(rewritten[0].hunks[0].rows).toEqual([
      { left: cell('del', '旧的一行'), right: cell('add', '新的一行') },
    ]);
  });
});
