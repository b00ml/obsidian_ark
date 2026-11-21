import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';
import { afterEach, expect, it, vi } from 'vitest';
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
});

// The real plugin frontend is the test subject, served exactly as the shell loads it.
const asset = readFileSync(new URL('../../../../plugins/collect/view.js', import.meta.url), 'utf8');

function harness(handler: (url: string, init?: RequestInit) => Promise<Response>) {
  const openNote = vi.fn();
  const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/v1/plugins')) return new Response(JSON.stringify({ plugins: [
      { name: 'collect', state: 'enabled', version: '0.1.0', error: null, trusted: true, view: '/v1/plugins/collect/assets/view.js' },
    ] }));
    if (url.endsWith('/assets/view.js')) return new Response(asset);
    return await handler(url, init);
  });
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), openNote,
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  return { views, openNote, fetcher };
}

async function mounted(h: ReturnType<typeof harness>, awaitText = 'Existing article'): Promise<HTMLElement> {
  await h.views.refresh();
  const container = dom.window.document.createElement('div');
  dom.window.document.body.append(container);
  disposeMount = h.views.views[0]!.mount(container) || null;
  await vi.waitFor(() => expect(container.textContent).toContain(awaitText));
  return container;
}

// Every field the view consumes: id/url/title/source/status/created_at/path plus the
// issue-02 keys summary/note_path/error per entry, the issue-07 lifecycle per entry,
// the issue-04 transcribe_job per entry, path/error per problem, and `entry` + `created`
// on the POST answer.
const initial = {
  entries: [{
    id: 'c-111111111111', url: 'https://example.com/posts/existing', title: 'Existing article',
    source: 'article', status: 'pending', created_at: '2026-11-21T09:00:00+08:00',
    path: 'Ark 工作区/collect/c-111111111111.md',
    summary: null, note_path: null, error: null, transcribe_job: null, lifecycle: 'active',
  }],
  problems: [],
};

const succeeded = {
  id: 'c-333333333333', url: 'https://example.com/posts/done', title: 'Done article',
  source: 'article', status: 'success', created_at: '2026-11-22T11:00:00+08:00',
  path: 'Ark 工作区/collect/c-333333333333.md',
  summary: '这篇文章讲清了采集条目与摘要笔记的分工。',
  note_path: '收件箱/采集/Done article-333333333333.md',
  error: null, transcribe_job: null, lifecycle: 'active',
};

const failed = {
  id: 'c-444444444444', url: 'https://example.com/posts/broken', title: 'Broken article',
  source: 'article', status: 'failed', created_at: '2026-11-22T12:00:00+08:00',
  path: 'Ark 工作区/collect/c-444444444444.md',
  summary: null, note_path: null,
  error: '页面需要登录才能查看，已拒绝返回内容',
  transcribe_job: null, lifecycle: 'active',
};

// A bili record exercises the second half of the source contract (backend SOURCES);
// every consumed field is spelled out like on the article fixtures.
const biliEntry = {
  id: 'c-555555555555', url: 'https://www.bilibili.com/video/BV1xx411c7mD', title: 'B 站视频条目',
  source: 'bili', status: 'pending', created_at: '2026-11-20T08:00:00+08:00',
  path: 'Ark 工作区/collect/c-555555555555.md',
  summary: null, note_path: null, error: null, transcribe_job: null, lifecycle: 'active',
};

/** The whole library used by the filter/sort tests, served newest-last to prove front-end ordering. */
const library = () => ({ entries: [biliEntry, failed, initial.entries[0], succeeded], problems: [] });

/** An issue-01/02 era record: no lifecycle key at all; the view reads it as active. */
const legacyEntry = {
  id: 'c-666666666666', url: 'https://example.com/posts/legacy', title: 'Legacy article',
  source: 'article', status: 'pending', created_at: '2026-11-19T08:00:00+08:00',
  path: 'Ark 工作区/collect/c-666666666666.md',
  summary: null, note_path: null, error: null,
};

function search(container: HTMLElement, value: string): void {
  const input = container.querySelector('input.ark-collect-search') as HTMLInputElement;
  input.value = value;
  input.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
}

function titles(container: HTMLElement): string[] {
  return [...container.querySelectorAll('.ark-collect-card-title')].map(node => node.textContent);
}

function type(container: HTMLElement, url: string, title = ''): HTMLButtonElement {
  const input = (selector: string) => container.querySelector(selector) as HTMLInputElement;
  input('input.ark-collect-url').value = url;
  input('input.ark-collect-input-title').value = title;
  return container.querySelector('button.ark-collect-submit') as HTMLButtonElement;
}

it('lists saved entries with their pending status and reports note problems', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({
      entries: [...initial.entries],
      problems: [{ path: 'Ark 工作区/collect/broken.md', error: 'unclosed collect entry frontmatter' }],
    }));
    throw Error(url);
  });
  const container = await mounted(h);
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(1);
  expect(container.textContent).toContain('Existing article');
  expect(container.textContent).toContain('https://example.com/posts/existing');
  expect(container.textContent).toContain('待处理'); // the explicit initial state, no summary claims
  const card = container.querySelector('.ark-collect-card') as HTMLElement;
  expect(card.textContent).not.toContain('摘要'); // a pending card claims no summary
  expect(card.querySelector('.ark-collect-card-summary')).toBeNull();
  expect(card.querySelector('.ark-collect-note-btn')).toBeNull();
  expect(container.textContent).toContain('broken.md'); // the service's note problem, kept visible
  h.views.dispose();
  expect(saveResult('collect-view-list', { cardCount: 1, problemShown: true, noSummaryClaims: true }))
    .toEqual({ cardCount: 1, problemShown: true, noSummaryClaims: true });
});

it('shows a success entry with its summary, a working note button and the source link', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [succeeded], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  const card = container.querySelector('.ark-collect-card') as HTMLElement;
  expect(card.textContent).toContain('成功');
  expect(card.querySelector('.ark-collect-card-summary')!.textContent).toBe(succeeded.summary);
  const noteBtn = card.querySelector('.ark-collect-note-btn') as HTMLButtonElement;
  expect(noteBtn.textContent).toBe('打开笔记');
  noteBtn.click();
  expect(h.openNote).toHaveBeenCalledWith(succeeded.note_path); // opens in Obsidian via ctx.openNote
  const link = card.querySelector('.ark-collect-card-link') as HTMLAnchorElement;
  expect(link.textContent).toBe('打开原文');
  expect(link.href).toBe('https://example.com/posts/done'); // the source link is reachable
  expect(card.querySelector('.ark-collect-card-error')).toBeNull();
  h.views.dispose();
  expect(saveResult('collect-view-success', {
    summaryShown: true, noteOpened: h.openNote.mock.calls.length === 1,
    sourceLinkHref: (card.querySelector('.ark-collect-card-link') as HTMLAnchorElement).href,
  })).toEqual({ summaryShown: true, noteOpened: true, sourceLinkHref: 'https://example.com/posts/done' });
});

it('shows a failed entry with the concrete reason and no fake summary or note button', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [failed], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Broken article');
  const card = container.querySelector('.ark-collect-card') as HTMLElement;
  expect(card.textContent).toContain('失败');
  expect(card.querySelector('.ark-collect-card-error')!.textContent).toContain('页面需要登录才能查看');
  expect(card.querySelector('.ark-collect-card-summary')).toBeNull();
  expect(card.querySelector('.ark-collect-note-btn')).toBeNull();
  expect(card.querySelector('.ark-collect-card-link')).toBeNull();
  h.views.dispose();
  expect(saveResult('collect-view-failed', { reasonShown: true, noSummary: true, noNoteButton: true }))
    .toEqual({ reasonShown: true, noSummary: true, noNoteButton: true });
});

it('shows the empty state when there are no entries', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, '没有采集条目');
  expect(container.textContent).toContain('没有采集条目');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0);
  h.views.dispose();
});

it('finds saved entries again after closing and reopening the page', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(initial));
    throw Error(url);
  });
  const first = await mounted(h);
  disposeMount?.();
  disposeMount = null;
  const again = dom.window.document.createElement('div');
  dom.window.document.body.append(again);
  disposeMount = h.views.views[0]!.mount(again) || null;
  await vi.waitFor(() => expect(again.textContent).toContain('Existing article'));
  expect(again.querySelectorAll('.ark-collect-card').length).toBe(1);
  expect(first.textContent).not.toContain('采集列表读取失败');
  h.views.dispose();
  expect(saveResult('collect-view-remount', { foundAfterReopen: true })).toEqual({ foundAfterReopen: true });
});

it('submits a link, clears the form and shows the created entry', async () => {
  let created: { body: string; method: string } | null = null;
  const saved = {
    id: 'c-222222222222', url: 'https://example.com/posts/new', title: 'new',
    source: 'article', status: 'pending', created_at: '2026-11-22T10:00:00+08:00',
    path: 'Ark 工作区/collect/c-222222222222.md',
    summary: null, note_path: null, error: null, lifecycle: 'active',
  };
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      created = { body: String(init.body), method: init.method };
      return new Response(JSON.stringify({ entry: saved, created: true }));
    }
    if (url.endsWith('/entries')) {
      const entries = created ? [...initial.entries, saved] : initial.entries;
      return new Response(JSON.stringify({ entries, problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h);
  const submit = type(container, 'https://example.com/posts/new');
  expect(container.querySelector('.ark-collect-notice')!.textContent).toBe(''); // no stale notice
  expect(submit.disabled).toBe(false);
  submit.click();
  expect((submit as HTMLButtonElement).disabled).toBe(true); // one POST runs the whole pipeline
  await vi.waitFor(() => expect(container.querySelectorAll('.ark-collect-card').length).toBe(2));
  expect(created).not.toBeNull();
  expect(created!.method).toBe('POST');
  // the title is optional: null rides along so the service derives one from the link
  expect(JSON.parse(created!.body)).toEqual({ url: 'https://example.com/posts/new', title: null });
  expect((container.querySelector('input.ark-collect-url') as HTMLInputElement).value).toBe('');
  expect(container.textContent).not.toContain('提交失败');
  expect(container.textContent).not.toContain('已存在相同来源');
  h.views.dispose();
  expect(saveResult('collect-view-create', { postedMethod: created!.method, formCleared: true }))
    .toEqual({ postedMethod: 'POST', formCleared: true });
});

it('presents the POST answer terminal state right away when the entry succeeds', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      return new Response(JSON.stringify({ entry: succeeded, created: true }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [succeeded], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, '采集列表');
  type(container, 'https://example.com/posts/done').click();
  await vi.waitFor(() => expect(container.querySelectorAll('.ark-collect-card').length).toBe(1));
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-summary')!.textContent).toBe(succeeded.summary));
  expect(container.querySelector('.ark-collect-note-btn')).not.toBeNull();
  h.views.dispose();
  expect(saveResult('collect-view-create-success', { terminalShown: true })).toEqual({ terminalShown: true });
});

it('keeps the entered link and shows the service reason when the submit fails', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      // a bili pipeline failure: the extension is not answering, the service says so
      return new Response(JSON.stringify({ error: '视频采集扩展未启用：ark-bili 扩展没有提供 bili_meta 工具' }),
        { status: 400 });
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify(initial));
    throw Error(url);
  });
  const container = await mounted(h);
  const submit = type(container, 'https://www.bilibili.com/video/BV1xx411c7mD');
  submit.click();
  await vi.waitFor(() => expect(container.textContent).toContain('提交失败'));
  expect(container.textContent).toContain('视频采集扩展未启用');
  expect((container.querySelector('input.ark-collect-url') as HTMLInputElement).value)
    .toBe('https://www.bilibili.com/video/BV1xx411c7mD'); // the entered values stay
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(initial.entries.length); // no fake card
  const button = container.querySelector('button.ark-collect-submit') as HTMLButtonElement;
  expect(button.disabled).toBe(false); // and the form is usable again
  expect(button.textContent).toBe('提交链接');
  h.views.dispose();
  expect(saveResult('collect-view-create-error', { errorShown: true, inputKept: true, noFakeCard: true }))
    .toEqual({ errorShown: true, inputKept: true, noFakeCard: true });
});

it('locates the original record on a duplicate submission without claiming a summary', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      return new Response(JSON.stringify({ entry: initial.entries[0], created: false }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify(initial));
    throw Error(url);
  });
  const container = await mounted(h);
  const submit = type(container, 'https://example.com/posts/existing?utm_source=rss');
  submit.click();
  await vi.waitFor(() => expect(container.textContent).toContain('已存在相同来源的采集条目'));
  expect(container.textContent).toContain('已定位到原记录');
  expect(container.textContent).toContain('待处理'); // the located record's real state
  expect(container.textContent).toContain('尚未生成摘要'); // never fakes a generated summary
  expect(container.textContent).not.toContain('摘要已生成');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(1); // no second entry
  expect((container.querySelector('input.ark-collect-url') as HTMLInputElement).value).toBe('');
  h.views.dispose();
  expect(saveResult('collect-view-duplicate', { locatedOriginal: true, noSummaryClaim: true, oneCard: true }))
    .toEqual({ locatedOriginal: true, noSummaryClaim: true, oneCard: true });
});

it('locates an already-successful duplicate without pretending to generate anything', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      return new Response(JSON.stringify({ entry: succeeded, created: false }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [succeeded], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  type(container, 'https://example.com/posts/done?utm_source=rss').click();
  await vi.waitFor(() => expect(container.textContent).toContain('已定位到原记录（成功）'));
  expect(container.textContent).not.toContain('尚未生成摘要'); // the record does have its note
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(1);
  h.views.dispose();
  expect(saveResult('collect-view-duplicate-success', { locatedSuccess: true, noFakeGeneration: true }))
    .toEqual({ locatedSuccess: true, noFakeGeneration: true });
});

it('shows the read failure without inventing entries', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ error: 'service offline' }), { status: 500 });
    throw Error(url);
  });
  const container = await mounted(h, '采集列表读取失败');
  expect(container.textContent).toContain('采集列表读取失败');
  expect(container.textContent).toContain('service offline');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0);
  h.views.dispose();
  expect(saveResult('collect-view-load-error', { errorShown: true, noFakeEntries: true }))
    .toEqual({ errorShown: true, noFakeEntries: true });
});

it('stops answering after disposal', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(initial));
    throw Error(url);
  });
  const container = await mounted(h);
  const calls = h.fetcher.mock.calls.length;
  disposeMount?.(); // the tab-close path runs the view's own mount disposer
  disposeMount = null;
  h.views.dispose();
  type(container, 'https://example.com/after-dispose').click();
  expect(h.fetcher.mock.calls.length).toBe(calls); // no request after the mount disposer ran
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(1); // and nothing re-rendered
});

function pickFilter(container: HTMLElement, selector: string, value: string): void {
  const select = container.querySelector(selector) as HTMLSelectElement;
  select.value = value;
  select.dispatchEvent(new dom.window.Event('change', { bubbles: true }));
}

it('combines source and status filters with the search as one AND', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(library()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  pickFilter(container, 'select.ark-collect-filter-source', 'bili'); // source narrowing alone
  expect(titles(container)).toEqual(['B 站视频条目']);
  pickFilter(container, 'select.ark-collect-filter-status', 'pending');
  expect(titles(container)).toEqual(['B 站视频条目']); // bili + pending still one
  pickFilter(container, 'select.ark-collect-filter-status', 'failed');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0); // bili has no failed entry
  expect(container.textContent).toContain('没有匹配当前筛选条件的条目'); // no-query no-match wording
  pickFilter(container, 'select.ark-collect-filter-source', 'article');
  expect(titles(container)).toEqual(['Broken article']); // article + failed
  pickFilter(container, 'select.ark-collect-filter-status', 'all');
  pickFilter(container, 'select.ark-collect-filter-source', 'all');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(4); // reset restores all
  search(container, 'done');
  pickFilter(container, 'select.ark-collect-filter-status', 'pending'); // search AND status
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0);
  search(container, 'existing');
  pickFilter(container, 'select.ark-collect-filter-status', 'pending'); // existing + pending
  expect(titles(container)).toEqual(['Existing article']);
  h.views.dispose();
});

it('sorts by collection time first and by title on request, independent of service order', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(library()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  // library() lists bili(20th), failed(22nd 12:00), initial(21st), succeeded(22nd 11:00):
  // service order differs from collection time, so newest-first proves the view re-sorts
  expect(titles(container)).toEqual(['Broken article', 'Done article', 'Existing article', 'B 站视频条目']);
  pickFilter(container, 'select.ark-collect-sort', 'title'); // alphabetical, locale compare
  expect(titles(container)).toEqual(['B 站视频条目', 'Broken article', 'Done article', 'Existing article']);
  pickFilter(container, 'select.ark-collect-sort', 'newest'); // switching back re-sorts by time
  expect(titles(container)).toEqual(['Broken article', 'Done article', 'Existing article', 'B 站视频条目']);
  h.views.dispose();
});

function selectedTitle(container: HTMLElement): string | null {
  const card = container.querySelector('.ark-collect-card-selected .ark-collect-card-title');
  return card ? card.textContent : null;
}

it('selects the first visible entry on load, follows card clicks and keeps a still-visible selection', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(library()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  // first load: the first visible (newest) entry is selected and the detail follows it
  expect(selectedTitle(container)).toBe('Broken article');
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.querySelector('.ark-collect-detail-title')!.textContent).toBe('Broken article');
  // clicking another card moves both the highlight and the detail
  const biliCard = [...container.querySelectorAll('.ark-collect-card')]
    .find(card => card.textContent!.includes('B 站视频条目')) as HTMLElement;
  biliCard.click();
  expect(selectedTitle(container)).toBe('B 站视频条目');
  expect((container.querySelector('.ark-collect-detail-title') as HTMLElement).textContent)
    .toBe('B 站视频条目');
  // a filter that keeps the selection visible does not move it
  pickFilter(container, 'select.ark-collect-filter-source', 'bili');
  expect(selectedTitle(container)).toBe('B 站视频条目');
  expect((container.querySelector('.ark-collect-detail-title') as HTMLElement).textContent)
    .toBe('B 站视频条目');
  h.views.dispose();
});

it('moves the selection to the first visible entry when filtered out and shows an empty detail otherwise', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(library()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  expect(selectedTitle(container)).toBe('Broken article');
  search(container, 'done'); // the selected entry no longer matches
  expect(selectedTitle(container)).toBe('Done article'); // selection follows the visible set
  expect((container.querySelector('.ark-collect-detail-title') as HTMLElement).textContent)
    .toBe('Done article');
  search(container, 'nomatch-xyz'); // nothing is visible at all
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0);
  expect(container.querySelector('.ark-collect-card-selected')).toBeNull();
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.textContent).toContain('没有选中的采集条目'); // distinct from any entry's detail
  expect(detail.querySelector('.ark-collect-detail-title')).toBeNull();
  h.views.dispose();
});

it('detail shows the real summary and opens the note for a success entry', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [succeeded], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.textContent).toContain('成功');
  expect(detail.textContent).toContain('网页'); // the source label
  expect(detail.querySelector('.ark-collect-detail-summary')!.textContent).toBe(succeeded.summary);
  const noteBtn = detail.querySelector('.ark-collect-note-btn') as HTMLButtonElement;
  noteBtn.click();
  expect(h.openNote).toHaveBeenCalledWith(succeeded.note_path); // opens in Obsidian from the detail
  expect(detail.textContent).toContain(succeeded.note_path); // the path stays visible for reference
  const link = detail.querySelector('.ark-collect-detail-url') as HTMLAnchorElement;
  expect(link.href).toBe(succeeded.url); // the source link is reachable from the detail
  h.views.dispose();
});

it('detail of a failed entry shows the concrete reason and never a summary', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [failed], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Broken article');
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.textContent).toContain('失败原因');
  expect(detail.textContent).toContain('页面需要登录才能查看');
  expect(detail.querySelector('.ark-collect-detail-summary')).toBeNull(); // no fabricated summary
  expect(detail.querySelector('.ark-collect-note-btn')).toBeNull(); // and no note to open
  h.views.dispose();
});

it('detail of a pending entry claims no summary before one exists', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(initial));
    throw Error(url);
  });
  const container = await mounted(h);
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.textContent).toContain('待处理');
  expect(detail.querySelector('.ark-collect-detail-summary')).toBeNull();
  expect(detail.querySelector('.ark-collect-note-btn')).toBeNull();
  h.views.dispose();
});

// issue-03 shape: a bili video whose local transcription started - the service keeps the
// entry pending and says so, and the view relays that message without faking an outcome.
const transcribing = {
  id: 'c-777777777777',
  url: 'https://www.bilibili.com/video/BV1nosub0001',
  title: '无字幕视频',
  source: 'bili', status: 'pending', created_at: '2026-11-22T13:00:00+08:00',
  path: 'Ark 工作区/collect/c-777777777777.md',
  summary: null, note_path: null,
  error: '本地转写已启动（任务 0a1b2c3d），完成后重试生成摘要',
  transcribe_job: '0a1b2c3d', lifecycle: 'active',
};

it('a pending bili entry shows the transcription wait, never a summary or a note', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [transcribing], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, '无字幕视频');
  const card = container.querySelector('.ark-collect-card') as HTMLElement;
  expect(card.querySelector('.ark-collect-card-pending')!.textContent).toBe(transcribing.error);
  expect(card.querySelector('.ark-collect-card-summary')).toBeNull(); // no fabricated summary
  expect(card.querySelector('.ark-collect-note-btn')).toBeNull(); // and no note to open yet
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.querySelector('.ark-collect-detail-pending')!.textContent).toBe(transcribing.error);
  expect(detail.querySelector('.ark-collect-detail-summary')).toBeNull();
  expect(detail.querySelector('.ark-collect-note-btn')).toBeNull();
  h.views.dispose();
  expect(saveResult('collect-view-pending-transcribing', { waitShown: true, noFakeSummary: true }))
    .toEqual({ waitShown: true, noFakeSummary: true });
});

it('locates a duplicate hidden by the current filters by clearing them and selecting the record', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      return new Response(JSON.stringify({ entry: succeeded, created: false }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [succeeded], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  search(container, 'nomatch-xyz'); // the existing record is hidden by the search
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0);
  type(container, 'https://example.com/posts/done?utm_source=rss').click();
  await vi.waitFor(() => expect(container.textContent).toContain('已定位到原记录'));
  expect(container.textContent).toContain('已清除搜索与筛选条件'); // the obstructing filters were lifted
  expect((container.querySelector('input.ark-collect-search') as HTMLInputElement).value).toBe('');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(1); // the record is visible again
  expect(selectedTitle(container)).toBe('Done article'); // and selected
  expect((container.querySelector('.ark-collect-detail-title') as HTMLElement).textContent)
    .toBe('Done article');
  h.views.dispose();
});

it('selects a duplicate that is already visible without touching the filters', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      return new Response(JSON.stringify({ entry: succeeded, created: false }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify(library()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  expect(selectedTitle(container)).toBe('Broken article'); // the default first-visible selection
  search(container, 'done'); // narrow to the record that is about to be duplicated
  type(container, 'https://example.com/posts/done?utm_source=rss').click();
  await vi.waitFor(() => expect(container.textContent).toContain('已定位到原记录（成功）'));
  expect(container.textContent).not.toContain('已清除搜索与筛选条件'); // nothing obstructed, nothing cleared
  expect((container.querySelector('input.ark-collect-search') as HTMLInputElement).value).toBe('done');
  expect(selectedTitle(container)).toBe('Done article'); // selected directly
  h.views.dispose();
});

it('selects the freshly created entry and its detail after a successful submit', async () => {
  const saved = {
    id: 'c-222222222222', url: 'https://example.com/posts/new', title: 'new',
    source: 'article', status: 'pending', created_at: '2026-11-22T10:00:00+08:00',
    path: 'Ark 工作区/collect/c-222222222222.md',
    summary: null, note_path: null, error: null, lifecycle: 'active',
  };
  let submitted = false;
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      submitted = true;
      return new Response(JSON.stringify({ entry: saved, created: true }));
    }
    if (url.endsWith('/entries')) {
      const entries = submitted ? [initial.entries[0], saved] : initial.entries;
      return new Response(JSON.stringify({ entries, problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h);
  expect(selectedTitle(container)).toBe('Existing article');
  type(container, 'https://example.com/posts/new').click();
  await vi.waitFor(() => expect(selectedTitle(container)).toBe('new')); // the record the user came to see
  expect((container.querySelector('.ark-collect-detail-title') as HTMLElement).textContent).toBe('new');
  h.views.dispose();
});

it('keeps the loaded entries and their filters when a reload fails', async () => {
  let reads = 0;
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      return new Response(JSON.stringify({ entry: initial.entries[0], created: false }));
    }
    if (url.endsWith('/entries')) {
      reads += 1;
      if (reads === 1) return new Response(JSON.stringify(library()));
      return new Response(JSON.stringify({ error: 'service offline' }), { status: 500 });
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  search(container, 'done'); // a filter is active while the reload breaks
  type(container, 'https://example.com/posts/existing?utm_source=rss').click(); // duplicate → locate
  await vi.waitFor(() => expect(container.textContent).toContain('采集列表读取失败'));
  expect(container.textContent).toContain('service offline');
  expect(titles(container)).toEqual(['Done article']); // the previous result stays, no fake data
  expect(container.textContent).not.toContain('没有采集条目'); // an error is never rendered as an empty library
  h.views.dispose();
});

it('searches titles, urls and sources case-insensitively and says when nothing matches', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(library()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(4);
  search(container, 'done'); // title substring, case-insensitive
  expect(titles(container)).toEqual(['Done article']);
  search(container, 'posts/existing'); // a fragment of the source link
  expect(titles(container)).toEqual(['Existing article']);
  search(container, 'B 站'); // the source's display label
  expect(titles(container)).toEqual(['B 站视频条目']);
  search(container, 'bili'); // the raw source value too
  expect(titles(container)).toEqual(['B 站视频条目']);
  search(container, 'nomatch-xyz');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0);
  expect(container.textContent).toContain('没有匹配「nomatch-xyz」的条目'); // distinct from the empty-library state
  search(container, ''); // clearing the query restores every entry
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(4);
  h.views.dispose();
});

// --- issue 07: lifecycle views (主列表/已归档/已丢弃), actions, locate, restore ---

function pickLifecycle(container: HTMLElement, value: string): void {
  const select = container.querySelector('select.ark-collect-lifecycle') as HTMLSelectElement;
  select.value = value;
  select.dispatchEvent(new dom.window.Event('change', { bubbles: true }));
}

/** One entry per lifecycle; the archived one carries a full success outcome with its note. */
const archivedEntry = {
  ...succeeded, id: 'c-777777777777', title: 'Archived article', url: 'https://example.com/posts/archived',
  created_at: '2026-11-18T09:00:00+08:00', path: 'Ark 工作区/collect/c-777777777777.md',
  lifecycle: 'archived',
};
const discardedEntry = {
  ...failed, id: 'c-888888888888', title: 'Discarded article', url: 'https://example.com/posts/discarded',
  created_at: '2026-11-17T09:00:00+08:00', path: 'Ark 工作区/collect/c-888888888888.md',
  lifecycle: 'discarded',
};
const mixedLibrary = () => ({ entries: [archivedEntry, discardedEntry, succeeded, failed], problems: [] });

it('splits the library into lifecycle views and keeps search working inside each', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(mixedLibrary()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  // the main list shows only active entries; archived and discarded stay out of it
  expect(titles(container)).toEqual(['Broken article', 'Done article']);
  // the archived view shows only the archived entry, outcome and note button intact
  pickLifecycle(container, 'archived');
  expect(titles(container)).toEqual(['Archived article']);
  expect(container.querySelector('.ark-collect-card-summary')!.textContent).toBe(archivedEntry.summary);
  expect(container.querySelector('.ark-collect-note-btn')).not.toBeNull();
  // search and status filters keep working inside the archived view
  search(container, 'done');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0);
  expect(container.textContent).toContain('没有匹配「done」的条目');
  search(container, 'arch');
  expect(titles(container)).toEqual(['Archived article']);
  search(container, '');
  // the discarded view shows the discarded entry, its failure reason untouched
  pickLifecycle(container, 'discarded');
  expect(titles(container)).toEqual(['Discarded article']);
  expect(container.textContent).toContain('页面需要登录才能查看');
  // back to the main list restores the daily reading order
  pickLifecycle(container, 'active');
  expect(titles(container)).toEqual(['Broken article', 'Done article']);
  h.views.dispose();
  expect(saveResult('collect-view-lifecycle-views', {
    mainListOnlyActive: true, archivedViewShowsOutcome: true, searchInsideArchived: true,
    discardedReasonKept: true,
  })).toEqual({
    mainListOnlyActive: true, archivedViewShowsOutcome: true, searchInsideArchived: true,
    discardedReasonKept: true,
  });
});

it('archives the selected entry from the detail and restores it back to the main list', async () => {
  let patched: { body: string; method: string } | null = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      patched = { body: String(init.body), method: init.method };
      const data = JSON.parse(String(init.body));
      const lifecycle = data.action === 'archive' ? 'archived' : 'active';
      return new Response(JSON.stringify({ entry: { ...succeeded, lifecycle } }));
    }
    if (url.endsWith('/entries')) {
      const archivedNow = patched !== null && JSON.parse(patched.body).action === 'archive';
      return new Response(JSON.stringify({
        entries: [{ ...succeeded, lifecycle: archivedNow ? 'archived' : 'active' }], problems: [],
      }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.querySelector('.ark-collect-action-archive')).not.toBeNull();
  expect(detail.querySelector('.ark-collect-action-discard')).not.toBeNull();
  (detail.querySelector('.ark-collect-action-archive') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('主列表没有')); // moved out of the main list
  expect(patched!.method).toBe('PATCH'); // a partial update of the entry, not a recreate
  expect(JSON.parse(patched!.body)).toEqual({ id: succeeded.id, action: 'archive' });
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0);
  // the archived view now holds the entry with its outcome; restore is the offered action
  pickLifecycle(container, 'archived');
  expect(titles(container)).toEqual(['Done article']);
  expect(container.querySelector('.ark-collect-card-summary')).not.toBeNull();
  const restoreBtn = container.querySelector('.ark-collect-action-restore') as HTMLButtonElement;
  expect(restoreBtn.textContent).toBe('恢复');
  restoreBtn.click();
  await vi.waitFor(() => expect(container.textContent).toContain('没有已归档的采集条目'));
  expect(JSON.parse(patched!.body)).toEqual({ id: succeeded.id, action: 'restore' });
  pickLifecycle(container, 'active');
  expect(titles(container)).toEqual(['Done article']); // back in the main list without re-collecting
  h.views.dispose();
  expect(saveResult('collect-view-archive-restore', {
    patchPayload: JSON.parse(patched!.body), mainListEmptied: true, restoredToMainList: true,
  })).toEqual({
    patchPayload: { id: succeeded.id, action: 'restore' }, mainListEmptied: true, restoredToMainList: true,
  });
});

it('discards an entry, keeps its summary and note link, and restores it from the discarded view', async () => {
  let action = '';
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      action = String(JSON.parse(String(init.body)).action);
      const lifecycle = action === 'discard' ? 'discarded' : 'active';
      return new Response(JSON.stringify({ entry: { ...succeeded, lifecycle } }));
    }
    if (url.endsWith('/entries')) {
      const discardedNow = action === 'discard';
      return new Response(JSON.stringify({
        entries: [{ ...succeeded, lifecycle: discardedNow ? 'discarded' : 'active' }], problems: [],
      }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  (container.querySelector('.ark-collect-action-discard') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('主列表没有')); // out of the daily list
  pickLifecycle(container, 'discarded');
  expect(titles(container)).toEqual(['Done article']); // the entry survives, only its view changed
  expect(container.querySelector('.ark-collect-card-summary')!.textContent).toBe(succeeded.summary);
  const noteBtn = container.querySelector('.ark-collect-note-btn') as HTMLButtonElement;
  expect(noteBtn).not.toBeNull(); // the linked Markdown note is untouched and openable
  noteBtn.click();
  expect(h.openNote).toHaveBeenCalledWith(succeeded.note_path);
  const link = container.querySelector('.ark-collect-card-link') as HTMLAnchorElement;
  expect(link.href).toBe(succeeded.url); // the original source is kept reachable
  (container.querySelector('.ark-collect-action-restore') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('没有已丢弃的采集条目'));
  pickLifecycle(container, 'active');
  expect(titles(container)).toEqual(['Done article']);
  h.views.dispose();
  expect(saveResult('collect-view-discard-restore', {
    discardedToView: true, noteStillOpen: h.openNote.mock.calls.length === 1, restored: true,
  })).toEqual({ discardedToView: true, noteStillOpen: true, restored: true });
});

it('keeps the entry in place and shows the reason when a lifecycle action fails', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      return new Response(JSON.stringify({ error: 'service busy, try again' }), { status: 400 });
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [succeeded], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  (container.querySelector('.ark-collect-action-archive') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('归档失败'));
  expect(container.textContent).toContain('service busy, try again');
  expect(titles(container)).toEqual(['Done article']); // the original state is kept
  expect(container.querySelector('.ark-collect-detail-title')!.textContent).toBe('Done article');
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.querySelector('.ark-collect-action-archive')).not.toBeNull(); // still actionable
  h.views.dispose();
  expect(saveResult('collect-view-lifecycle-error', { reasonShown: true, stateKept: true }))
    .toEqual({ reasonShown: true, stateKept: true });
});

it('locates a duplicate of an archived source by switching to the archived view without restoring', async () => {
  let patches = 0;
  const record = { ...succeeded, id: 'c-777777777777', title: 'Archived article',
    url: 'https://example.com/posts/archived', path: 'Ark 工作区/collect/c-777777777777.md',
    lifecycle: 'archived' };
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      return new Response(JSON.stringify({ entry: record, created: false }));
    }
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      patches += 1;
      return new Response(JSON.stringify({ entry: record }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [record], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, '主列表没有'); // the archived record is not in the main list
  type(container, 'https://example.com/posts/archived?utm_source=rss').click();
  await vi.waitFor(() => expect(container.textContent).toContain('已定位到原记录'));
  expect(container.textContent).toContain('已切换到已归档视图'); // the record's own view
  expect(container.textContent).toContain('未恢复'); // and the promise that nothing was restored
  expect(titles(container)).toEqual(['Archived article']); // the archived view is showing the record
  expect(selectedTitle(container)).toBe('Archived article'); // found and selected
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.textContent).toContain('已归档'); // the lifecycle badge
  expect(detail.querySelector('.ark-collect-action-restore')).not.toBeNull(); // restore stays explicit
  expect(detail.querySelector('.ark-collect-action-archive')).toBeNull();
  expect(patches).toBe(0); // no automatic restore was ever requested
  h.views.dispose();
  expect(saveResult('collect-view-locate-archived', {
    switchedToArchived: true, selectedLocated: true, noAutoRestore: patches === 0,
  })).toEqual({ switchedToArchived: true, selectedLocated: true, noAutoRestore: true });
});

it('locates a discarded duplicate in the discarded view, still without restoring', async () => {
  let patches = 0;
  const record = { ...succeeded, lifecycle: 'discarded' };
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      return new Response(JSON.stringify({ entry: record, created: false }));
    }
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      patches += 1;
      return new Response(JSON.stringify({ entry: record }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [record], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, '主列表没有');
  type(container, 'https://example.com/posts/done').click();
  await vi.waitFor(() => expect(container.textContent).toContain('已切换到已丢弃视图'));
  expect(container.textContent).toContain('未恢复');
  expect(titles(container)).toEqual(['Done article']); // the discarded view is showing the record
  expect(selectedTitle(container)).toBe('Done article');
  expect(patches).toBe(0);
  h.views.dispose();
});

it('treats an entry without a lifecycle key as active and offers the archive actions', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [legacyEntry], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Legacy article');
  expect(titles(container)).toEqual(['Legacy article']); // visible in the main list
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.querySelector('.ark-collect-action-archive')).not.toBeNull();
  expect(detail.textContent).not.toContain('已归档'); // no lifecycle badge for the implicit active
  h.views.dispose();
});

// --- issue 04: retry a failed or pending entry on the original record ---

it('offers retry for a failed entry and lands the terminal answer on the same record', async () => {
  let patched: { body: string; method: string } | null = null;
  let retried = false;
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      patched = { body: String(init.body), method: init.method };
      retried = true;
      return new Response(JSON.stringify({ entry: succeeded }));
    }
    if (url.endsWith('/entries')) {
      return new Response(JSON.stringify({ entries: [retried ? succeeded : failed], problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Broken article');
  const card = container.querySelector('.ark-collect-card') as HTMLElement;
  expect((card.querySelector('.ark-collect-retry-btn') as HTMLButtonElement).textContent).toBe('重试');
  const detailRetry = container.querySelector('.ark-collect-detail .ark-collect-retry-btn') as HTMLButtonElement;
  expect(detailRetry).not.toBeNull(); // the detail offers the same retry
  detailRetry.click();
  // the flight state at once: the button disables itself into 重试中…, nothing faked
  const flying = container.querySelector('.ark-collect-retry-btn') as HTMLButtonElement;
  expect(flying.disabled).toBe(true);
  expect(flying.textContent).toBe('重试中…');
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-summary')!.textContent)
    .toBe(succeeded.summary));
  expect(patched!.method).toBe('PATCH');
  expect(JSON.parse(patched!.body)).toEqual({ id: failed.id, action: 'retry' }); // the original record's id
  expect(container.querySelectorAll('.ark-collect-retry-btn').length).toBe(0); // success needs no retry
  expect(container.querySelector('.ark-collect-note-btn')).not.toBeNull(); // the note link arrived
  expect(container.textContent).not.toContain('重试失败');
  h.views.dispose();
  expect(saveResult('collect-view-retry-success', {
    payload: JSON.parse(patched!.body), flightShown: true, terminalShown: true,
  })).toEqual({ payload: { id: failed.id, action: 'retry' }, flightShown: true, terminalShown: true });
});

it('keeps the failed record and shows the reason when the retry request fails', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      return new Response(JSON.stringify({ error: '条目正在处理中，请等待本次处理完成再试' }), { status: 400 });
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [failed], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Broken article');
  (container.querySelector('.ark-collect-retry-btn') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('重试失败'));
  expect(container.textContent).toContain('条目正在处理中'); // the service's reason, not a fake state
  expect(container.querySelector('.ark-collect-card-error')!.textContent)
    .toContain('页面需要登录才能查看'); // the original record and its reason stay
  expect(container.querySelector('.ark-collect-card-summary')).toBeNull(); // never a fabricated summary
  const button = container.querySelector('.ark-collect-retry-btn') as HTMLButtonElement;
  expect(button.disabled).toBe(false); // usable again
  expect(button.textContent).toBe('重试');
  h.views.dispose();
  expect(saveResult('collect-view-retry-error', { reasonShown: true, stateKept: true, noFakeSuccess: true }))
    .toEqual({ reasonShown: true, stateKept: true, noFakeSuccess: true });
});

it('a pending entry retries the transcription wait and reports it without faking progress', async () => {
  let patched: string | null = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      patched = String(init.body);
      return new Response(JSON.stringify({ entry: transcribing, transcribing: true }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [transcribing], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, '无字幕视频');
  const button = container.querySelector('.ark-collect-retry-btn') as HTMLButtonElement;
  expect(button.textContent).toBe('重试'); // one label for both failed and pending
  button.click();
  await vi.waitFor(() => expect(container.textContent).toContain('本地转写仍在进行'));
  expect(patched).not.toBeNull();
  expect(JSON.parse(patched!)).toEqual({ id: transcribing.id, action: 'retry' });
  expect(container.querySelector('.ark-collect-card-pending')!.textContent).toBe(transcribing.error);
  expect(container.querySelector('.ark-collect-card-summary')).toBeNull(); // still no summary claim
  expect((container.querySelector('.ark-collect-retry-btn') as HTMLButtonElement).disabled).toBe(false);
  h.views.dispose();
  expect(saveResult('collect-view-retry-transcribing', { waitReported: true, stillPending: true }))
    .toEqual({ waitReported: true, stillPending: true });
});

it('a second click while a retry is in flight sends no second request', async () => {
  let patches = 0;
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      patches += 1;
      return new Response(JSON.stringify({ entry: succeeded }));
    }
    if (url.endsWith('/entries')) {
      return new Response(JSON.stringify({ entries: [patches ? succeeded : failed], problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Broken article');
  const button = container.querySelector('.ark-collect-retry-btn') as HTMLButtonElement;
  button.click();
  button.click(); // the flight state is already set: this click is a no-op
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-summary')).not.toBeNull());
  expect(patches).toBe(1); // exactly one PATCH for the double click
  h.views.dispose();
  expect(saveResult('collect-view-retry-double-click', { singleRequest: patches === 1 }))
    .toEqual({ singleRequest: true });
});

it('a success entry offers no retry anywhere', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [succeeded], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  expect(container.querySelectorAll('.ark-collect-retry-btn').length).toBe(0); // card and detail alike
  h.views.dispose();
});
