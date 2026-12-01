import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PluginViews } from '../pluginViews';
import { saveResult } from './fixtures/result';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
vi.stubGlobal('document', dom.window.document);
/** The view's mount disposer: the shell owns it in production, the tests call it here. */
let disposeMount: (() => void) | null = null;
afterEach(() => {
  disposeMount?.();
  disposeMount = null;
  dom.window.document.body.replaceChildren();
  vi.useRealTimers();
});

// The real plugin frontend is the test subject, served exactly as the shell loads it.
const asset = readFileSync(new URL('../../../../plugins/gardener/view.js', import.meta.url), 'utf8');

function harness(handler: (url: string, init?: RequestInit) => Promise<Response>) {
  const openNote = vi.fn();
  const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/v1/plugins')) return new Response(JSON.stringify({ plugins: [
      { name: 'gardener', state: 'enabled', version: '0.1.0', error: null, trusted: true,
        view: '/v1/plugins/gardener/assets/view.js', settings: true, notifications: false },
    ] }));
    if (url.endsWith('/assets/view.js')) return new Response(asset);
    return await handler(url, init);
  });
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), openNote,
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  return { views, openNote, fetcher };
}

/**
 * Mount the view and wait for its first load to land.
 *
 * The await target is the folder line the load writes, not any text the static shell carries:
 * the loaded-state signal has to be something only the async path produces, or `waitFor` returns
 * on the CSS/hint markup and every later assertion races the fetch.
 */
async function mounted(
  h: ReturnType<typeof harness>,
  loaded: (container: HTMLElement) => boolean = container =>
    (container.querySelector('.ark-gardener-folder')?.textContent ?? '').startsWith('成熟笔记文件夹：'),
): Promise<HTMLElement> {
  await h.views.refresh();
  const container = dom.window.document.createElement('div');
  dom.window.document.body.append(container);
  disposeMount = h.views.views[0]!.mount(container) || null;
  await vi.waitFor(() => expect(loaded(container)).toBe(true));
  return container;
}

const jobRows = (container: HTMLElement) => [...container.querySelectorAll('.ark-gardener-job')];

const click = (node: Element | null | undefined) =>
  (node as HTMLElement).dispatchEvent(new dom.window.Event('click', { bubbles: true }));

// The job rows the view renders: an unfinished job, a finished one with a full report, a merged
// target, a finished one whose report could not be parsed, and a failed one.
const running = {
  id: 'job-running', kind: 'synthesize', status: 'running', entry: 'folder', folder: '整理/',
  material: '笔记', target: null, sources: [{ path: '笔记/甲.md', content_hash: 'a' }],
  source_count: 1, report: null, report_is_valid: false, result_text: '',
  error: null, commit: null, usage: { input: 0, output: 0 },
  created_at: '2026-12-01T10:00:00+08:00', started_at: '2026-12-01T10:00:01+08:00', ended_at: null,
};

const reported = {
  id: 'job-reported', kind: 'synthesize', status: 'succeeded', entry: 'paths', folder: '整理/',
  material: null, target: null,
  sources: [{ path: '笔记/甲.md', content_hash: 'a' }, { path: '笔记/乙.md', content_hash: 'b' }],
  source_count: 2,
  report: {
    created: [{ path: '整理/甲乙两篇的实证结论.md', sources: ['笔记/甲.md', '笔记/乙.md'] }],
    modified: [],
    deletions: [],
  },
  report_is_valid: true, result_text: '已整理出《甲乙两篇的实证结论》。',
  error: null, commit: 'abc1234', usage: { input: 10, output: 5 },
  created_at: '2026-12-01T09:00:00+08:00', started_at: '2026-12-01T09:00:01+08:00',
  ended_at: '2026-12-01T09:02:00+08:00',
};

const merged = {
  id: 'job-merged', kind: 'synthesize', status: 'succeeded', entry: 'paths', folder: '整理/',
  material: null, target: '整理/已有成熟笔记.md',
  sources: [{ path: '笔记/丙.md', content_hash: 'c' }],
  source_count: 1,
  report: {
    created: [],
    modified: [{ path: '整理/已有成熟笔记.md', sources: ['笔记/丙.md'] }],
    deletions: [],
  },
  report_is_valid: true, result_text: '已并入已有笔记。',
  error: null, commit: 'def5678', usage: { input: 8, output: 4 },
  created_at: '2026-12-01T08:00:00+08:00', started_at: '2026-12-01T08:00:01+08:00',
  ended_at: '2026-12-01T08:01:00+08:00',
};

const invalidReport = {
  id: 'job-invalid', kind: 'synthesize', status: 'succeeded', entry: 'tag', folder: '整理/',
  material: '结论', target: null,
  sources: [{ path: '笔记/甲.md', content_hash: 'a' }],
  source_count: 1, report: null, report_is_valid: false,
  result_text: '我整理了一下，但忘了附报告。',
  error: null, commit: 'aaa1111', usage: { input: 3, output: 2 },
  created_at: '2026-12-01T07:00:00+08:00', started_at: '2026-12-01T07:00:01+08:00',
  ended_at: '2026-12-01T07:01:00+08:00',
};

const failed = {
  id: 'job-failed', kind: 'synthesize', status: 'failed', entry: 'folder', folder: '整理/',
  material: '笔记', target: null, sources: [], source_count: 0,
  report: null, report_is_valid: false, result_text: '',
  error: 'model 调用失败：503', commit: null, usage: { input: 0, output: 0 },
  created_at: '2026-12-01T06:00:00+08:00', started_at: '2026-12-01T06:00:01+08:00',
  ended_at: '2026-12-01T06:00:05+08:00',
};

const library = { folder: '整理/', jobs: [running, reported, merged, invalidReport, failed] };

// Ticket 05: a finished job whose report carries deletion suggestions, and one whose execution has
// already happened. The suggestion rows are what the report pane must turn into checkboxes.
const withDeletions = {
  ...reported,
  id: 'job-deletions',
  report: {
    created: [{ path: '整理/甲乙两篇的实证结论.md', sources: ['笔记/甲.md', '笔记/乙.md'] }],
    modified: [],
    deletions: [
      { path: '笔记/甲.md', absorbed_by: '整理/甲乙两篇的实证结论.md', reason: '结论已全部并入该笔记', outcome: null },
      { path: '笔记/乙.md', absorbed_by: '整理/甲乙两篇的实证结论.md', reason: '结论已全部并入该笔记', outcome: null },
    ],
  },
  execution: null,
  created_at: '2026-12-01T05:00:00+08:00', ended_at: '2026-12-01T05:01:00+08:00',
};

const executed = {
  ...withDeletions,
  id: 'job-executed',
  report: {
    ...withDeletions.report,
    deletions: [
      { path: '笔记/甲.md', absorbed_by: '整理/甲乙两篇的实证结论.md', reason: '结论已全部并入该笔记', outcome: '已删除' },
      { path: '笔记/乙.md', absorbed_by: '整理/甲乙两篇的实证结论.md', reason: '结论已全部并入该笔记', outcome: '未选' },
    ],
  },
  execution: {
    executed_at: '2026-12-01T05:02:00+08:00',
    results: [
      { path: '笔记/甲.md', outcome: '已删除' },
      { path: '笔记/乙.md', outcome: '未选' },
    ],
    summary: 'deleted 笔记/甲.md',
  },
  created_at: '2026-12-01T04:00:00+08:00', ended_at: '2026-12-01T04:01:00+08:00',
};

const withSuggestions = { folder: '整理/', jobs: [withDeletions, executed] };

const notes = { notes: [
  { path: '笔记/甲.md', title: '甲' },
  { path: '笔记/乙.md', title: '乙' },
] };

const served = (body: unknown) => async () => new Response(JSON.stringify(body));

describe('the gardener workbench view', () => {
  it('registers one view and shows the configured mature-note folder', async () => {
    const h = harness(served(library));
    await h.views.refresh();
    expect(h.views.views.map(v => v.id)).toEqual(['plugin:gardener/workbench']);
    expect(h.views.views[0]!.label).toBe('知识园丁');
    expect(h.views.views[0]!.icon).toBe('sprout');

    const container = await mounted(h);
    expect(saveResult('gardener-view-folder', {
      folderShown: container.querySelector('.ark-gardener-folder')?.textContent,
      entries: [...container.querySelectorAll('.ark-gardener-entry')].map(b => b.textContent),
    })).toEqual({
      folderShown: '成熟笔记文件夹：整理/',
      entries: ['目录', '标签', '手动多选'],
    });
  });

  it('offers the three material entries and switches the visible panel', async () => {
    const h = harness(served(library));
    const container = await mounted(h);
    const panels = () => ({
      folder: !(container.querySelector('#ark-gardener-folder')!.closest('.ark-gardener-field') as HTMLElement).hidden,
      tag: !(container.querySelector('#ark-gardener-tag')!.closest('.ark-gardener-field') as HTMLElement).hidden,
    });
    const initial = panels();
    click(container.querySelector('.ark-gardener-entry[data-entry="tag"]'));
    const afterTag = panels();
    click(container.querySelector('.ark-gardener-entry[data-entry="folder"]'));
    const backToFolder = panels();

    expect(saveResult('gardener-view-entries', { initial, afterTag, backToFolder })).toEqual({
      initial: { folder: true, tag: false },
      afterTag: { folder: false, tag: true },
      backToFolder: { folder: true, tag: false },
    });
  });

  it('submits a folder job and renders the running row with its status', async () => {
    const posted: Array<{ url: string; body: unknown }> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/jobs') && init?.method === 'POST') {
        posted.push({ url, body: JSON.parse(String(init.body)) });
        return new Response(JSON.stringify({ id: 'job-running', entry: 'folder', folder: '整理/',
          source_count: 1, sources: [], target: null }));
      }
      return new Response(JSON.stringify(library));
    });
    const container = await mounted(h);
    (container.querySelector('#ark-gardener-folder') as HTMLInputElement).value = '笔记';
    click(container.querySelector('.ark-gardener-run'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-submit', {
      body: posted[0]!.body,
      statusText: container.querySelector('.ark-gardener-status-running')?.textContent,
    })).toEqual({
      body: { entry: 'folder', folder: '笔记' },
      statusText: '运行中',
    });
  });

  it('sends the target note with the submission when the field is filled', async () => {
    const posted: Array<Record<string, unknown>> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/jobs') && init?.method === 'POST') {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ id: 'job-merged' }));
      }
      return new Response(JSON.stringify(library));
    });
    const container = await mounted(h);
    (container.querySelector('#ark-gardener-folder') as HTMLInputElement).value = '笔记';
    (container.querySelector('#ark-gardener-target') as HTMLInputElement).value = '整理/已有成熟笔记.md';
    click(container.querySelector('.ark-gardener-run'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-target', posted[0])).toEqual({
      entry: 'folder', folder: '笔记', target: '整理/已有成熟笔记.md',
    });
  });

  it('loads the note list and submits the hand-picked paths', async () => {
    const posted: Array<Record<string, unknown>> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/notes')) return new Response(JSON.stringify(notes));
      if (url.endsWith('/jobs') && init?.method === 'POST') {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ id: 'job-reported' }));
      }
      return new Response(JSON.stringify(library));
    });
    const container = await mounted(h);
    click(container.querySelector('.ark-gardener-entry[data-entry="paths"]'));
    click(container.querySelector('.ark-gardener-load'));
    await vi.waitFor(() => expect(container.querySelectorAll('.ark-gardener-source').length).toBe(2));
    const boxes = [...container.querySelectorAll('.ark-gardener-source input')] as HTMLInputElement[];
    boxes[0]!.click();
    boxes[1]!.click();
    click(container.querySelector('.ark-gardener-run'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-paths', {
      body: posted[0],
      selected: container.textContent!.includes('已选 2 / 2'),
      titles: [...container.querySelectorAll('.ark-gardener-source-title')].map(n => n.textContent),
    })).toEqual({
      body: { entry: 'paths', paths: ['笔记/甲.md', '笔记/乙.md'] },
      selected: true,
      titles: ['甲', '乙'],
    });
  });

  it('opens a candidate note in the vault from the pick list', async () => {
    const h = harness(async (url) => {
      if (url.endsWith('/notes')) return new Response(JSON.stringify(notes));
      return new Response(JSON.stringify(library));
    });
    const container = await mounted(h);
    click(container.querySelector('.ark-gardener-entry[data-entry="paths"]'));
    click(container.querySelector('.ark-gardener-load'));
    await vi.waitFor(() => expect(container.querySelectorAll('.ark-gardener-source').length).toBe(2));
    click(container.querySelector('.ark-gardener-source-pick'));

    expect(saveResult('gardener-view-open-candidate', h.openNote.mock.calls.map(call => call[0])))
      .toEqual(['笔记/甲.md']);
  });

  it('shows the parsed report: created notes with their sources, clickable to open', async () => {
    const h = harness(served(library));
    const container = await mounted(h);
    click(jobRows(container)[1]);
    await vi.waitFor(() => expect(container.textContent).toContain('整理报告'));

    const text = container.textContent!;
    const path = container.querySelector('.ark-gardener-note-path') as HTMLButtonElement;
    const sources = [...container.querySelectorAll('.ark-gardener-src')].map(b => b.textContent);
    click(path);
    click(container.querySelector('.ark-gardener-src'));

    expect(saveResult('gardener-view-report', {
      hasTitle: text.includes('整理报告'),
      hasCreatedGroup: text.includes('新建 1 篇'),
      notePath: path.textContent,
      sources,
      openedNotes: h.openNote.mock.calls.map(call => call[0]),
      noDeletionUi: container.querySelectorAll('input[type="checkbox"]').length === 0,
    })).toEqual({
      hasTitle: true,
      hasCreatedGroup: true,
      notePath: '整理/甲乙两篇的实证结论.md',
      sources: ['笔记/甲.md', '笔记/乙.md'],
      openedNotes: ['整理/甲乙两篇的实证结论.md', '笔记/甲.md'],
      noDeletionUi: true,
    });
  });

  it('shows a merged target under 修改 and not under 新建', async () => {
    const h = harness(served(library));
    const container = await mounted(h);
    click(jobRows(container)[2]);
    await vi.waitFor(() => expect(container.textContent).toContain('修改 1 篇'));

    // Scope the group assertions to the report section: the static form hints mention
    // 新建/并入 too, so a whole-container substring test would pass for the wrong reason.
    const reportText = container.querySelector('.ark-gardener-report')!.textContent!;
    expect(saveResult('gardener-view-merged', {
      hasModified: reportText.includes('修改 1 篇'),
      hasCreated: reportText.includes('新建'),
      notePath: (container.querySelector('.ark-gardener-note-path') as HTMLButtonElement).textContent,
      subject: (jobRows(container)[2]!.querySelector('.ark-gardener-job-title') as HTMLElement).textContent,
    })).toEqual({
      hasModified: true,
      hasCreated: false,
      notePath: '整理/已有成熟笔记.md',
      subject: '并入 整理/已有成熟笔记.md',
    });
  });

  it('says the report is invalid and offers nothing to act on', async () => {
    const h = harness(served(library));
    const container = await mounted(h);
    click(jobRows(container)[3]);
    await vi.waitFor(() => expect(container.textContent).toContain('报告格式无效'));

    expect(saveResult('gardener-view-invalid', {
      sentence: container.querySelector('.ark-gardener-invalid')?.textContent,
      rawShown: container.querySelector('.ark-gardener-raw')?.textContent,
      // the spec's hard rule: an unusable report means no deletion option at all
      noCheckboxes: container.querySelectorAll('input[type="checkbox"]').length === 0,
      noDeleteButton: [...container.querySelectorAll('button')]
        .every(button => !String(button.textContent).includes('删除')),
    })).toEqual({
      sentence: '报告格式无效，删除建议不可执行',
      rawShown: '我整理了一下，但忘了附报告。',
      noCheckboxes: true,
      noDeleteButton: true,
    });
  });

  it('shows the failure reason, and a queued job says it is waiting', async () => {
    const h = harness(served({ folder: '整理/', jobs: [failed] }));
    const container = await mounted(h);
    click(jobRows(container)[0]);
    await vi.waitFor(() => expect(container.textContent).toContain('503'));

    disposeMount?.();
    disposeMount = null;
    dom.window.document.body.replaceChildren();
    const queued = { ...running, id: 'job-queued', status: 'queued', started_at: null };
    const h2 = harness(served({ folder: '整理/', jobs: [queued] }));
    const container2 = await mounted(h2);
    click(jobRows(container2)[0]);
    await vi.waitFor(() => expect(container2.textContent).toContain('排队'));

    expect(saveResult('gardener-view-states', {
      failedReason: container.querySelector('.ark-gardener-failed')?.textContent,
      queuedText: container2.querySelector('.ark-gardener-progress')?.textContent,
    })).toEqual({
      failedReason: 'model 调用失败：503',
      queuedText: '作业已排队，轮到时开始整理。',
    });
  });

  it('renders an interrupted job as the fifth state rather than dropping it', async () => {
    // Ticket 03's `interrupted`: the service restart killed a running job. It is terminal, and
    // the page must show it (and its reason) instead of leaving a job that never finishes.
    const interrupted = {
      ...failed, id: 'job-interrupted', status: 'interrupted',
      error: '服务重启，作业被中断（原状态 running）',
    };
    const h = harness(served({ folder: '整理/', jobs: [interrupted] }));
    const container = await mounted(h);
    click(jobRows(container)[0]);
    await vi.waitFor(() => expect(container.textContent).toContain('服务重启'));

    expect(saveResult('gardener-view-interrupted', {
      statusText: container.querySelector('.ark-gardener-status-interrupted')?.textContent,
      reasonShown: container.textContent!.includes('服务重启，作业被中断'),
      rows: jobRows(container).length,
    })).toEqual({ statusText: '已中断', reasonShown: true, rows: 1 });
  });

  it('shows the server refusal verbatim when a submission is rejected', async () => {
    const h = harness(async (url, init) => {
      if (url.endsWith('/jobs') && init?.method === 'POST') {
        return new Response(JSON.stringify({ error: '目录 空目录/ 下没有找到可整理的来源笔记，请换一个目录或标签' }),
          { status: 400 });
      }
      return new Response(JSON.stringify({ folder: '整理/', jobs: [] }));
    });
    const container = await mounted(h);
    (container.querySelector('#ark-gardener-folder') as HTMLInputElement).value = '空目录/';
    click(container.querySelector('.ark-gardener-run'));
    await vi.waitFor(() => expect(container.textContent).toContain('提交失败'));

    expect(saveResult('gardener-view-refusal', {
      problem: container.querySelector('.ark-gardener-problem')?.textContent,
      listStillEmpty: container.textContent!.includes('还没有整理作业'),
    })).toEqual({
      problem: '提交失败：目录 空目录/ 下没有找到可整理的来源笔记，请换一个目录或标签 (HTTP 400)',
      listStillEmpty: true,
    });
  });

  it('shows each row’s model usage, so a run’s cost is readable without opening it', async () => {
    const h = harness(served(library));
    const container = await mounted(h);
    const subs = [...container.querySelectorAll('.ark-gardener-job-sub')].map(node => node.textContent);

    // `reported` spent 10 in / 5 out, `merged` 8 in / 4 out, `invalidReport` 3 in / 2 out, and
    // the running job and the failed one have spent nothing yet - zero renders no column.
    expect(saveResult('gardener-view-usage', {
      reported: subs.find(text => String(text).includes('手动多选 2 篇')),
      running: subs[0],
      hasUsagePerRow: subs.filter(text => String(text).includes('入 /')).length,
    })).toEqual({
      reported: '手动多选 2 篇 · 2026-12-01 09:00 · 10 入 / 5 出',
      running: '目录 笔记 · 2026-12-01 10:00',
      hasUsagePerRow: 3,
    });
  });

  it('shows the failure reason on the row and the 预算用尽 sentence verbatim', async () => {
    const budget = {
      ...failed, id: 'job-budget', entry: 'paths', material: null, source_count: 1,
      error: '预算用尽，作业以失败结束：当天的模型预算已用完，明天再跑或调高 [budget.agent] daily_tokens'
        + '（Daily token limit reached (500/1)）',
    };
    const h = harness(served({ folder: '整理/', jobs: [budget] }));
    const container = await mounted(h);

    expect(saveResult('gardener-view-budget', {
      rowReason: container.querySelector('.ark-gardener-job-reason')?.textContent,
      saysBudget: container.textContent!.includes('预算用尽'),
    })).toEqual({ rowReason: budget.error, saysBudget: true });
  });

  it('offers 重跑 on failed and interrupted rows only, and adds the new job on click', async () => {
    const interrupted = {
      ...failed, id: 'job-interrupted', status: 'interrupted',
      error: '服务重启，作业被中断（原状态 running）',
    };
    const rerunJob = {
      ...failed, id: 'job-rerun', status: 'running', error: null, sources: failed.sources,
      created_at: '2026-12-01T11:00:00+08:00',
    };
    const posted: string[] = [];
    let submitted = false;
    const h = harness(async (url, init) => {
      if (init?.method === 'POST' && url.includes('/rerun')) {
        posted.push(url);
        submitted = true;
        return new Response(JSON.stringify({ id: 'job-rerun' }));
      }
      const jobs = [...library.jobs, interrupted, ...(submitted ? [rerunJob] : [])];
      return new Response(JSON.stringify({ folder: '整理/', jobs }));
    });
    const container = await mounted(h);
    const buttons = [...container.querySelectorAll('.ark-gardener-rerun')];
    const rowsWithButton = buttons.map(button =>
      (button.closest('.ark-gardener-job-row')!.querySelector('.ark-gardener-status') as HTMLElement).textContent);

    click(buttons[0]);
    await vi.waitFor(() => expect(posted.length).toBe(1));
    // A rerun opens on the new run's report, which needs the list to be re-read first.
    await vi.waitFor(() => expect(container.querySelector('.ark-gardener-job-on')).not.toBeNull());

    expect(saveResult('gardener-view-rerun', {
      offeredOn: rowsWithButton,
      url: posted[0],
      openedRowStatus: (container.querySelector('.ark-gardener-job-on .ark-gardener-status') as HTMLElement).textContent,
      // `succeeded` and the running job never offer it
      allButtons: buttons.length,
    })).toEqual({
      offeredOn: ['失败', '已中断'],
      url: 'http://localhost:8650/v1/plugins/gardener/jobs/job-failed/rerun',
      openedRowStatus: '运行中',
      allButtons: 2,
    });
  });

  it('shows each rerun refusal as the reason in the user’s words', async () => {
    const reasons = {
      'job-failed': 'job job-failed already succeeded: its writes are one committed snapshot, so there is nothing to rerun - submit a new job instead',
    };
    const h = harness(async (url, init) => {
      if (init?.method === 'POST' && url.includes('/rerun')) {
        const id = url.split('/jobs/')[1]!.replace('/rerun', '');
        return new Response(JSON.stringify({ error: reasons[id as keyof typeof reasons] }), { status: 400 });
      }
      return new Response(JSON.stringify({ folder: '整理/', jobs: [failed] }));
    });
    const container = await mounted(h);
    click(container.querySelector('.ark-gardener-rerun'));
    await vi.waitFor(() => expect(container.querySelector('.ark-gardener-problem')?.textContent).toContain('重跑失败'));

    // The route's own English reason is mapped to the user's words; the HTTP suffix the shell
    // appends is dropped with it, because the status is not the interesting part here.
    expect(saveResult('gardener-view-rerun-refusal', {
      problem: container.querySelector('.ark-gardener-problem')?.textContent,
      stillOneRow: jobRows(container).length,
    })).toEqual({
      problem: '重跑失败：这个作业已经成功，没有可重跑的',
      stillOneRow: 1,
    });
  });

  it('opens the report of the job a routed notification names, before or after the mount', async () => {
    const h = harness(served(library));
    await h.views.refresh();
    const view = h.views.views[0]!;

    // The shell's order: the tab is switched (mount happens), then the view is revealed.
    const container = dom.window.document.createElement('div');
    dom.window.document.body.append(container);
    disposeMount = view.mount(container) || null;
    await vi.waitFor(() => expect(container.querySelectorAll('.ark-gardener-job').length).toBe(5));
    view.reveal?.({ job: 'job-merged' });
    await vi.waitFor(() => expect(container.querySelector('.ark-gardener-job-on')).not.toBeNull());

    const reportText = container.querySelector('.ark-gardener-report')!.textContent!;
    const afterMount = {
      pickedStatus: (container.querySelector('.ark-gardener-job-on .ark-gardener-status') as HTMLElement).textContent,
      reportForThatJob: reportText.includes('整理/已有成熟笔记.md'),
    };

    // The other order: the reveal arrives while the view is unmounted (the shell had not
    // switched to it yet), and the mount that follows opens where the notice pointed.
    disposeMount?.();
    disposeMount = null;
    dom.window.document.body.replaceChildren();
    view.reveal?.({ job: 'job-failed' });
    const second = dom.window.document.createElement('div');
    dom.window.document.body.append(second);
    disposeMount = view.mount(second) || null;
    await vi.waitFor(() => expect(second.querySelectorAll('.ark-gardener-job').length).toBe(5));
    await vi.waitFor(() => expect(second.querySelector('.ark-gardener-job-on')).not.toBeNull());

    expect(saveResult('gardener-view-reveal', {
      afterMount,
      beforeMount: {
        pickedStatus: (second.querySelector('.ark-gardener-job-on .ark-gardener-status') as HTMLElement).textContent,
        reportForThatJob: second.querySelector('.ark-gardener-report')!.textContent!.includes('model 调用失败：503'),
      },
    })).toEqual({
      afterMount: { pickedStatus: '已完成', reportForThatJob: true },
      beforeMount: { pickedStatus: '失败', reportForThatJob: true },
    });
  });

  it('does not poll once every job is settled, and stops everything on dispose', async () => {    const h = harness(served({ folder: '整理/', jobs: [reported] }));
    const container = await mounted(h);
    const callsAfterMount = h.fetcher.mock.calls.length;
    // A settled job arms no poll: the page's only requests are the ones the mount made.
    await new Promise(resolve => setTimeout(resolve, 60));
    const polledWhileSettled = h.fetcher.mock.calls.length > callsAfterMount;

    disposeMount?.();
    disposeMount = null;
    expect(saveResult('gardener-view-dispose', {
      polledWhileSettled,
      rootClassRemoved: container.classList.contains('ark-gardener-view'),
    })).toEqual({ polledWhileSettled: false, rootClassRemoved: false });
  });
});

// ---------------------------------------------- ticket 05: the deletion suggestions
//
// Every assertion below is scoped to `.ark-gardener-deletions` or `.ark-gardener-invalid-report`,
// never to `container.textContent`: the static form hints mention deletion-adjacent words, so a
// whole-container substring check passes for the wrong reason (ticket 04 hit that twice).

describe('the gardener workbench deletion suggestions', () => {
  /** Open one job's report and wait for the pane class the branch under test writes. */
  async function openReport(h: ReturnType<typeof harness>, index = 0, pane = '.ark-gardener-deletions') {
    const container = await mounted(h);
    click(jobRows(container)[index]);
    await vi.waitFor(() => expect(container.querySelector(pane)).not.toBeNull());
    return container;
  }

  it('renders each suggestion with its source, absorber and reason, and one checkbox', async () => {
    const h = harness(served(withSuggestions));
    const container = await openReport(h);
    const pane = container.querySelector('.ark-gardener-deletions') as HTMLElement;

    expect(saveResult('gardener-view-deletions', {
      sources: [...pane.querySelectorAll('.ark-gardener-note-path')].map(n => n.textContent),
      absorbers: [...pane.querySelectorAll('.ark-gardener-absorber')].map(n => n.textContent),
      reasons: [...pane.querySelectorAll('.ark-gardener-deletion-reason')].map(n => n.textContent),
      // the checkbox is the only input the deletion pane may own, and each row has exactly one
      checkboxes: pane.querySelectorAll('input[type="checkbox"]').length,
      executeLabel: (pane.querySelector('.ark-gardener-delete-run') as HTMLButtonElement)?.textContent,
      executeDisabledUntilTicked: (pane.querySelector('.ark-gardener-delete-run') as HTMLButtonElement)?.disabled,
    })).toEqual({
      sources: ['笔记/甲.md', '笔记/乙.md'],
      absorbers: ['并入 整理/甲乙两篇的实证结论.md', '并入 整理/甲乙两篇的实证结论.md'],
      reasons: ['结论已全部并入该笔记', '结论已全部并入该笔记'],
      checkboxes: 2,
      executeLabel: '执行删除',
      executeDisabledUntilTicked: true,
    });
  });

  it('posts exactly the ticked paths to /delete and nothing for the unticked ones', async () => {
    const posted: Array<{ url: string; body: { job: string; selected: string[] } }> = [];
    const h = harness(async (url, init) => {
      if (url.endsWith('/delete') && init?.method === 'POST') {
        posted.push({ url, body: JSON.parse(String(init.body)) });
        return new Response(JSON.stringify({ job: 'job-deletions', executed: true }));
      }
      return new Response(JSON.stringify(withSuggestions));
    });
    const container = await openReport(h);
    const pane = container.querySelector('.ark-gardener-deletions') as HTMLElement;
    const boxes = [...pane.querySelectorAll('input[type="checkbox"]')] as HTMLInputElement[];
    boxes[0]!.click();
    await vi.waitFor(() => expect((pane.querySelector('.ark-gardener-delete-run') as HTMLButtonElement).disabled).toBe(false));
    click(pane.querySelector('.ark-gardener-delete-run'));
    await vi.waitFor(() => expect(posted.length).toBe(1));

    expect(saveResult('gardener-view-delete-request', posted[0]!.body)).toEqual({
      job: 'job-deletions',
      selected: ['笔记/甲.md'],
    });
  });

  it('shows 已删除 / 未选 per suggestion once an execution is recorded, with no checkbox left', async () => {
    const h = harness(served(withSuggestions));
    const container = await openReport(h, 1);
    const pane = container.querySelector('.ark-gardener-deletions') as HTMLElement;

    expect(saveResult('gardener-view-deletion-outcomes', {
      outcomes: [...pane.querySelectorAll('.ark-gardener-outcome')].map(n => n.textContent),
      // a decided row is a fact, so there is nothing left to tick and no way to click again
      checkboxes: pane.querySelectorAll('input[type="checkbox"]').length,
      hasExecute: pane.querySelector('.ark-gardener-delete-run') !== null,
    })).toEqual({
      outcomes: ['已删除', '未选'],
      checkboxes: 0,
      hasExecute: false,
    });
  });

  it('shows the pinned sentence and the raw answer with no checkbox at all when the report is invalid', async () => {
    const h = harness(served(library));
    const container = await openReport(h, 3, '.ark-gardener-invalid-report');
    const pane = container.querySelector('.ark-gardener-invalid-report') as HTMLElement;

    expect(saveResult('gardener-view-invalid-no-checkbox', {
      sentence: pane.querySelector('.ark-gardener-invalid')?.textContent,
      raw: pane.querySelector('.ark-gardener-raw')?.textContent,
      // Structural, not incidental: the invalid branch builds this subtree and returns it, so
      // there is no deletion pane for a checkbox to appear in.
      noDeletionPane: container.querySelector('.ark-gardener-deletions') === null,
      noCheckboxesAnywhere: container.querySelectorAll('input[type="checkbox"]').length === 0,
      noExecuteButton: [...container.querySelectorAll('button')]
        .every(button => !String(button.textContent).includes('执行删除')),
    })).toEqual({
      sentence: '报告格式无效，删除建议不可执行',
      raw: '我整理了一下，但忘了附报告。',
      noDeletionPane: true,
      noCheckboxesAnywhere: true,
      noExecuteButton: true,
    });
  });

  it('opens the source and the absorbing mature note from a suggestion row', async () => {
    const h = harness(served(withSuggestions));
    const container = await openReport(h);
    const pane = container.querySelector('.ark-gardener-deletions') as HTMLElement;
    click(pane.querySelector('.ark-gardener-note-path'));
    click(pane.querySelector('.ark-gardener-absorber'));

    expect(saveResult('gardener-view-deletion-open', h.openNote.mock.calls.map(call => call[0])))
      .toEqual(['笔记/甲.md', '整理/甲乙两篇的实证结论.md']);
  });

  it('a report with no suggestions says so instead of showing an empty execute row', async () => {
    const h = harness(served(library));
    const container = await openReport(h, 1);
    const pane = container.querySelector('.ark-gardener-deletions') as HTMLElement;

    expect(saveResult('gardener-view-no-deletions', {
      text: pane.textContent,
      checkboxes: pane.querySelectorAll('input[type="checkbox"]').length,
      hasExecute: pane.querySelector('.ark-gardener-delete-run') !== null,
    })).toEqual({ text: '删除建议这次整理没有删除建议。', checkboxes: 0, hasExecute: false });
  });
});
