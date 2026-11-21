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
// issue-02 keys summary/note_path/error per entry, path/error per problem, and
// `entry` + `created` on the POST answer.
const initial = {
  entries: [{
    id: 'c-111111111111', url: 'https://example.com/posts/existing', title: 'Existing article',
    source: 'article', status: 'pending', created_at: '2026-11-21T09:00:00+08:00',
    path: 'Ark 工作区/collect/c-111111111111.md',
    summary: null, note_path: null, error: null,
  }],
  problems: [],
};

const succeeded = {
  id: 'c-333333333333', url: 'https://example.com/posts/done', title: 'Done article',
  source: 'article', status: 'success', created_at: '2026-11-22T11:00:00+08:00',
  path: 'Ark 工作区/collect/c-333333333333.md',
  summary: '这篇文章讲清了采集条目与摘要笔记的分工。',
  note_path: '收件箱/采集/Done article-333333333333.md',
  error: null,
};

const failed = {
  id: 'c-444444444444', url: 'https://example.com/posts/broken', title: 'Broken article',
  source: 'article', status: 'failed', created_at: '2026-11-22T12:00:00+08:00',
  path: 'Ark 工作区/collect/c-444444444444.md',
  summary: null, note_path: null,
  error: '页面需要登录才能查看，已拒绝返回内容',
};

// A bili record exercises the second half of the source contract (backend SOURCES);
// every consumed field is spelled out like on the article fixtures.
const biliEntry = {
  id: 'c-555555555555', url: 'https://www.bilibili.com/video/BV1xx411c7mD', title: 'B 站视频条目',
  source: 'bili', status: 'pending', created_at: '2026-11-20T08:00:00+08:00',
  path: 'Ark 工作区/collect/c-555555555555.md',
  summary: null, note_path: null, error: null,
};

/** The whole library used by the filter/sort tests, served newest-last to prove front-end ordering. */
const library = () => ({ entries: [biliEntry, failed, initial.entries[0], succeeded], problems: [] });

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
    summary: null, note_path: null, error: null,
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
      return new Response(JSON.stringify({ error: 'bilibili links are not supported yet: Collect currently accepts web article links only' }),
        { status: 400 });
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify(initial));
    throw Error(url);
  });
  const container = await mounted(h);
  const submit = type(container, 'https://www.bilibili.com/video/BV1xx411c7mD');
  submit.click();
  await vi.waitFor(() => expect(container.textContent).toContain('提交失败'));
  expect(container.textContent).toContain('bilibili links are not supported yet');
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
    summary: null, note_path: null, error: null,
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
