import { JSDOM } from 'jsdom';
import { options, render } from 'preact';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mountSplitDiffView, SplitDiffView, type SplitDiffLoadData, type SplitDiffViewProps } from '../splitDiff/SplitDiffView';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
vi.stubGlobal('document', dom.window.document);
vi.stubGlobal('window', dom.window);
vi.stubGlobal('HTMLElement', dom.window.HTMLElement);
// Preact defers hook effects through `options.requestAnimationFrame`, whose default fallback is
// a 35ms timer. Point it at one macrotask hop so `flush` below deterministically settles
// render -> effect -> promise reactions without real-time waits.
options.requestAnimationFrame = ((cb: () => void) => setTimeout(() => cb(), 0)) as typeof options.requestAnimationFrame;

/** Deferred promise so tests decide the order in which async loads settle. */
function defer<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

const UNIFIED_PAIR = [
  'diff --git a/notes/plan.md b/notes/plan.md',
  '--- a/notes/plan.md',
  '+++ b/notes/plan.md',
  '@@ -1,3 +1,3 @@',
  ' 标题',
  '-旧的第二行',
  '+新的第二行',
  ' 结尾',
].join('\n');

const UNIFIED_MULTI = [
  UNIFIED_PAIR,
  'diff --git a/notes/next.md b/notes/next.md',
  '--- a/notes/next.md',
  '+++ b/notes/next.md',
  '@@ -1 +1 @@',
  '-只删不加',
  '+只删不加。',
].join('\n');

const UNIFIED_NEW_FILE = [
  'diff --git a/fresh.md b/fresh.md',
  'new file mode 100644',
  '--- /dev/null',
  '+++ b/fresh.md',
  '@@ -0,0 +1 @@',
  '+第一行',
].join('\n');

const UNIFIED_DELETED_FILE = [
  'diff --git a/gone.md b/gone.md',
  'deleted file mode 100644',
  '--- a/gone.md',
  '+++ /dev/null',
  '@@ -1 +0,0 @@',
  '-告别的行',
].join('\n');

let body: HTMLElement;

beforeEach(() => {
  body = dom.window.document.body as HTMLElement;
});
afterEach(() => {
  body.replaceChildren();
});

function mount(props: SplitDiffViewProps): HTMLElement {
  const host = dom.window.document.createElement('div') as HTMLElement;
  body.appendChild(host);
  render(<SplitDiffView {...props} />, host);
  return host;
}

describe('SplitDiffView rendering', () => {
  it('renders one file section with path header, status badge and +/- text markers', () => {
    const host = mount({ diff: UNIFIED_PAIR });
    const section = host.querySelector('.ark-diff-file');
    expect(section?.getAttribute('aria-label')).toBe('notes/plan.md（修改）');
    expect(host.querySelector('.ark-diff-file-path')?.textContent).toBe('notes/plan.md');
    expect(host.querySelector('.ark-diff-file-status')?.textContent).toBe('修改');
    const markers = [...host.querySelectorAll('.ark-diff-marker')].map((m) => m.textContent);
    expect(markers).toContain('-');
    expect(markers).toContain('+');
    expect(markers).toContain(' ');
    expect(host.textContent).toContain('旧的第二行');
    expect(host.textContent).toContain('新的第二行');
  });

  it('renders multi-file diffs as separate sections with their own headers', () => {
    const host = mount({ diff: UNIFIED_MULTI });
    const paths = [...host.querySelectorAll('.ark-diff-file-path')].map((p) => p.textContent);
    expect(paths).toEqual(['notes/plan.md', 'notes/next.md']);
    expect(host.querySelectorAll('.ark-diff-file')).toHaveLength(2);
  });

  it('shows word-level ins/del marks for a partial edit instead of the whole line', () => {
    // Only 「优化→重构」 and 「速度→性能」 change inside an otherwise shared line.
    const host = mount({
      diff: [
        'diff --git a/x.md b/x.md',
        '--- a/x.md',
        '+++ b/x.md',
        '@@ -1,2 +1,2 @@',
        '-优化API的速度',
        '+重构API的性能',
      ].join('\n'),
    });
    const delText = [...host.querySelectorAll('del')].map((e) => e.textContent);
    const insText = [...host.querySelectorAll('ins')].map((e) => e.textContent);
    expect(delText).toEqual(['优化', '速度']);
    expect(insText).toEqual(['重构', '性能']);
  });

  it('renders a new file with only added cells and an empty left column', () => {
    const host = mount({ diff: UNIFIED_NEW_FILE });
    expect(host.querySelector('.ark-diff-file-status')?.textContent).toBe('新增');
    expect(host.querySelectorAll('.ark-diff-kind-add')).toHaveLength(1);
    expect(host.querySelectorAll('.ark-diff-cell-empty')).toHaveLength(1);
    expect(host.querySelectorAll('.ark-diff-kind-del')).toHaveLength(0);
    expect(host.textContent).toContain('第一行');
  });

  it('renders a deleted file with only removed cells and an empty right column', () => {
    const host = mount({ diff: UNIFIED_DELETED_FILE });
    expect(host.querySelector('.ark-diff-file-status')?.textContent).toBe('删除');
    expect(host.querySelectorAll('.ark-diff-kind-del')).toHaveLength(1);
    expect(host.querySelectorAll('.ark-diff-cell-empty')).toHaveLength(1);
    expect(host.querySelectorAll('.ark-diff-kind-add')).toHaveLength(0);
  });

  it('accepts structured before/after file pairs as input', () => {
    const host = mount({
      files: [{ path: '日记.md', before: '第一段\n旧的一句', after: '第一段\n新的一句' }],
    });
    expect(host.querySelector('.ark-diff-file-path')?.textContent).toBe('日记.md');
    // One context row renders as two cells (old side + new side).
    expect(host.querySelectorAll('.ark-diff-kind-context')).toHaveLength(2);
    expect(host.querySelectorAll('.ark-diff-kind-del')).toHaveLength(1);
    expect(host.querySelectorAll('.ark-diff-kind-add')).toHaveLength(1);
  });

  it('keeps a CJK mixed edit word-level in structured input too', () => {
    const host = mount({
      files: [{ path: '中英.md', before: '优化API的速度', after: '重构API的性能' }],
    });
    expect([...host.querySelectorAll('del')].map((e) => e.textContent)).toEqual(['优化', '速度']);
    expect([...host.querySelectorAll('ins')].map((e) => e.textContent)).toEqual(['重构', '性能']);
  });

  it('exposes the requested layout as a class, auto by default', () => {
    expect(mount({ diff: UNIFIED_PAIR }).querySelector('.ark-diff')?.className).toContain('ark-diff--auto');
    expect(mount({ diff: UNIFIED_PAIR, layout: 'stacked' }).querySelector('.ark-diff')?.className).toContain(
      'ark-diff--stacked',
    );
    expect(mount({ diff: UNIFIED_PAIR, layout: 'split' }).querySelector('.ark-diff')?.className).toContain(
      'ark-diff--split',
    );
  });

  it('announces the whole region for assistive tech', () => {
    const host = mount({ diff: UNIFIED_PAIR });
    expect(host.querySelector('.ark-diff')?.getAttribute('role')).toBe('region');
    expect(host.querySelector('.ark-diff')?.getAttribute('aria-label')).toBe('快照前后对比');
  });
});

describe('SplitDiffView states', () => {
  it('shows a visible empty state for an empty diff', () => {
    const host = mount({ diff: '' });
    expect(host.textContent).toContain('没有变更内容');
    expect(host.querySelector('.ark-diff-file')).toBeNull();
  });

  it('shows a visible empty state for non-diff text like "(no changes)"', () => {
    expect(mount({ diff: '(no changes)' }).textContent).toContain('没有变更内容');
  });

  it('shows a visible loading state', () => {
    const host = mount({ loading: true });
    expect(host.textContent).toContain('载入中');
    expect(host.querySelector('.ark-diff-file')).toBeNull();
  });

  it('shows a visible error state with an alert role', () => {
    const host = mount({ error: '无法读取快照' });
    expect(host.querySelector('[role="alert"]')?.textContent).toContain('无法读取快照');
    expect(host.querySelector('.ark-diff-file')).toBeNull();
  });
});

describe('SplitDiffView async loader race guard', () => {
  it('discards a stale load that resolves after a newer generation', async () => {
    const slow = defer<SplitDiffLoadData>();
    const fast = defer<SplitDiffLoadData>();
    const load = vi.fn((gen: number) => (gen === 0 ? slow.promise : fast.promise));

    const host = dom.window.document.createElement('div') as HTMLElement;
    body.appendChild(host);
    render(<SplitDiffView load={load} generation={0} />, host);
    await flush();
    expect(load).toHaveBeenNthCalledWith(1, 0);
    expect(host.textContent).toContain('载入中');

    // The user moves on: a newer generation starts and resolves FIRST.
    render(<SplitDiffView load={load} generation={1} />, host);
    await flush();
    expect(load).toHaveBeenNthCalledWith(2, 1);
    fast.resolve({ diff: UNIFIED_PAIR });
    await flush();
    expect(host.textContent).toContain('新的第二行');

    // The old response settles LAST — it must never overwrite the newer view.
    slow.resolve({ diff: UNIFIED_DELETED_FILE });
    await flush();
    expect(host.textContent).toContain('新的第二行');
    expect(host.textContent).not.toContain('告别的行');
    expect(host.textContent).not.toContain('gone.md');
  });

  it('surfaces a loader failure as the error state', async () => {
    const failing = defer<SplitDiffLoadData>();
    const host = mount({ load: () => failing.promise, generation: 0 });
    await flush();
    failing.reject(new Error('网络错误'));
    await flush();
    expect(host.querySelector('[role="alert"]')?.textContent).toContain('网络错误');
  });

  it('accepts a plain string or a file list as the loader payload', async () => {
    const gate = defer<SplitDiffLoadData>();
    const host = mount({ load: () => gate.promise, generation: 0 });
    await flush();
    gate.resolve(UNIFIED_PAIR);
    await flush();
    expect(host.querySelector('.ark-diff-file-path')?.textContent).toBe('notes/plan.md');

    const gate2 = defer<SplitDiffLoadData>();
    const host2 = mount({ load: () => gate2.promise, generation: 0 });
    await flush();
    gate2.resolve([{ path: '结构化.md', before: 'a', after: 'b' }]);
    await flush();
    expect(host2.querySelector('.ark-diff-file-path')?.textContent).toBe('结构化.md');
  });
});

describe('mountSplitDiffView', () => {
  it('mounts into a plain element and unmounts cleanly', () => {
    const host = dom.window.document.createElement('div') as HTMLElement;
    body.appendChild(host);
    const unmount = mountSplitDiffView(host, { diff: UNIFIED_PAIR });
    expect(host.querySelector('.ark-diff-file')).not.toBeNull();
    unmount();
    expect(host.querySelector('.ark-diff-file')).toBeNull();
  });
});
