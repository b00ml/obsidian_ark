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
// the issue-04 transcribe_job per entry, the issue-06 category/tags per entry,
// path/error per problem, and `entry` + `created` on the POST answer.
const initial = {
  entries: [{
    id: 'c-111111111111', url: 'https://example.com/posts/existing', title: 'Existing article',
    source: 'article', status: 'pending', created_at: '2026-11-21T09:00:00+08:00',
    path: 'Ark 工作区/collect/c-111111111111.md',
    summary: null, note_path: null, error: null, transcribe_job: null, lifecycle: 'active',
    category: null, tags: [], template: '简要摘要',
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
  category: null, tags: [], template: '简要摘要',
};

const failed = {
  id: 'c-444444444444', url: 'https://example.com/posts/broken', title: 'Broken article',
  source: 'article', status: 'failed', created_at: '2026-11-22T12:00:00+08:00',
  path: 'Ark 工作区/collect/c-444444444444.md',
  summary: null, note_path: null,
  error: '页面需要登录才能查看，已拒绝返回内容',
  transcribe_job: null, lifecycle: 'active',
  category: null, tags: [], template: '简要摘要',
};

// A bili record exercises the second half of the source contract (backend SOURCES);
// every consumed field is spelled out like on the article fixtures.
const biliEntry = {
  id: 'c-555555555555', url: 'https://www.bilibili.com/video/BV1xx411c7mD', title: 'B 站视频条目',
  source: 'bili', status: 'pending', created_at: '2026-11-20T08:00:00+08:00',
  path: 'Ark 工作区/collect/c-555555555555.md',
  summary: null, note_path: null, error: null, transcribe_job: null, lifecycle: 'active',
  category: null, tags: [], template: '简要摘要',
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

// The prototype's controls live in the sidebar and the tab row: the source and tag
// filters are toggle chips, the category filter is the sidebar's category list, the
// status filter is shared by the tabs and the sidebar's status views, and the old
// lifecycle select became the sidebar's view group.
function pickStatus(container: HTMLElement, value: string): void {
  (container.querySelector(`.ark-collect-tab[data-status="${value}"]`) as HTMLButtonElement).click();
}

function pickSource(container: HTMLElement, value: string): void {
  (container.querySelector(`.ark-collect-side-source[data-source="${value}"]`) as HTMLButtonElement).click();
}

function pickCat(container: HTMLElement, value: string): void {
  (container.querySelector(`.ark-collect-side-cat[data-category="${value}"]`) as HTMLButtonElement).click();
}

function pickTag(container: HTMLElement, tag: string): void {
  (container.querySelector(`.ark-collect-side-tag[data-tag="${tag}"]`) as HTMLButtonElement).click();
}

function pickView(container: HTMLElement, view: string): void {
  // the main list is the sidebar's 全部条目 view; archived/discarded keep their names
  const selector = view === 'active'
    ? '.ark-collect-side-link[data-view="all"]'
    : `.ark-collect-side-link[data-view="${view}"]`;
  (container.querySelector(selector) as HTMLButtonElement).click();
}

function clearTags(container: HTMLElement): void {
  for (const chip of [...container.querySelectorAll('.ark-collect-side-tag.active')]) {
    (chip as HTMLElement).click();
  }
}

function activeCat(container: HTMLElement): string | null {
  const active = container.querySelector('.ark-collect-side-cat.active') as HTMLElement | null;
  return active ? (active.dataset.category ?? '') : null;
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
  expect(container.textContent).toContain('粘贴一个网页文章或 B 站视频链接开始采集'); // both sources named
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0);
  h.views.dispose();
});

it('tells the truth about what the submit form accepts: articles and bili videos alike', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(initial));
    throw Error(url);
  });
  const container = await mounted(h);
  const urlInput = container.querySelector('input.ark-collect-url') as HTMLInputElement;
  expect(urlInput.placeholder).toBe('粘贴 B 站视频或网页文章链接');
  const hint = container.querySelector('.ark-collect-hint') as HTMLElement;
  expect(hint.textContent).toContain('网页文章与 B 站视频链接都可提交'); // both sources, not "coming soon"
  expect(hint.textContent).toContain('bilibili.com 直链'); // the documented part contract
  expect(hint.textContent).toContain('短链上的 ?p= 不生效'); // the short-link caveat the service keeps
  expect(hint.textContent).not.toContain('即将支持'); // the bili pipeline shipped in issue 03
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
  // the title is optional: null rides along so the service derives one from the link;
  // the template choice rides too (issue 09), and the default is 简要摘要
  expect(JSON.parse(created!.body))
    .toEqual({ url: 'https://example.com/posts/new', title: null, template: '简要摘要' });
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
  expect(button.textContent).toBe('开始采集');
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

it('replaces the loading placeholder with an explicit error state when the first read fails', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ error: 'service offline' }), { status: 500 });
    throw Error(url);
  });
  const container = await mounted(h, '采集列表读取失败');
  const list = container.querySelector('.ark-collect-list') as HTMLElement;
  expect(list.querySelector('.ark-collect-loading')).toBeNull(); // the placeholder did not stick around
  expect(list.textContent).toContain('采集列表读取失败'); // an explicit error state in the list region
  expect(container.querySelector('.ark-collect-problem')!.textContent).toContain('service offline');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0);
  expect(container.textContent).not.toContain('没有采集条目'); // an error is not an empty library
  h.views.dispose();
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
  pickSource(container, 'bili'); // source narrowing alone
  expect(titles(container)).toEqual(['B 站视频条目']);
  pickStatus(container, 'pending');
  expect(titles(container)).toEqual(['B 站视频条目']); // bili + pending still one
  pickStatus(container, 'failed');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0); // bili has no failed entry
  expect(container.textContent).toContain('没有匹配当前筛选条件的条目'); // no-query no-match wording
  pickSource(container, 'article');
  expect(titles(container)).toEqual(['Broken article']); // article + failed
  pickStatus(container, 'all');
  pickSource(container, 'article'); // the active chip toggles back to 全部来源
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(4); // reset restores all
  search(container, 'done');
  pickStatus(container, 'pending'); // search AND status
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0);
  search(container, 'existing');
  pickStatus(container, 'pending'); // existing + pending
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
  pickSource(container, 'bili');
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
  transcribe_job: '0a1b2c3d', lifecycle: 'active', template: '简要摘要',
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
// the lifecycle views are the sidebar's view group now (pickView, defined above)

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
  pickView(container, 'archived');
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
  pickView(container, 'discarded');
  expect(titles(container)).toEqual(['Discarded article']);
  expect(container.textContent).toContain('页面需要登录才能查看');
  // back to the main list restores the daily reading order
  pickView(container, 'active');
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

it('offers no retry for a failed or waiting entry outside the active lifecycle, restore stays', async () => {
  // the backend refuses a retry on an archived or discarded record (restoring is the
  // explicit way back), so those views show no retry button - card, row or detail
  const archivedFailed = { ...failed, id: 'c-999111111111', title: 'Archived broken',
    lifecycle: 'archived', path: 'Ark 工作区/collect/c-999111111111.md' };
  const discardedWait = { ...transcribing, id: 'c-999222222222', title: 'Discarded wait',
    lifecycle: 'discarded', path: 'Ark 工作区/collect/c-999222222222.md' };
  const h = harness(async url => {
    if (url.endsWith('/entries')) {
      return new Response(JSON.stringify({ entries: [discardedWait, archivedFailed], problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h, '主列表没有'); // neither record is in the main list
  expect(container.querySelectorAll('.ark-collect-retry-btn').length).toBe(0);
  pickView(container, 'archived');
  expect(titles(container)).toEqual(['Archived broken']); // the failed record, reason intact
  expect(container.textContent).toContain('页面需要登录才能查看');
  expect(container.querySelectorAll('.ark-collect-retry-btn').length).toBe(0); // card keeps quiet
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.querySelector('.ark-collect-retry-btn')).toBeNull(); // and so does the detail
  expect(detail.querySelector('.ark-collect-action-restore')).not.toBeNull(); // restore stays
  pickMode(container, 'button.ark-collect-mode-list');
  expect(rowTitles(container)).toEqual(['Archived broken']);
  expect(rows(container)[0].querySelector('.ark-collect-retry-btn')).toBeNull(); // no row retry either
  pickMode(container, 'button.ark-collect-mode-cards');
  pickView(container, 'discarded');
  expect(titles(container)).toEqual(['Discarded wait']); // a waiting record gets no retry too
  expect(container.querySelectorAll('.ark-collect-retry-btn').length).toBe(0);
  expect(container.querySelector('.ark-collect-detail .ark-collect-action-restore')).not.toBeNull();
  h.views.dispose();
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
  pickView(container, 'archived');
  expect(titles(container)).toEqual(['Done article']);
  expect(container.querySelector('.ark-collect-card-summary')).not.toBeNull();
  const restoreBtn = container.querySelector('.ark-collect-action-restore') as HTMLButtonElement;
  expect(restoreBtn.textContent).toBe('恢复');
  restoreBtn.click();
  await vi.waitFor(() => expect(container.textContent).toContain('没有已归档的采集条目'));
  expect(JSON.parse(patched!.body)).toEqual({ id: succeeded.id, action: 'restore' });
  pickView(container, 'active');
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
  pickView(container, 'discarded');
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
  pickView(container, 'active');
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

// ---- issue 06: categories and tags ----

/** A record carrying the organizing metadata; `category` references the definition by name. */
const categorized = {
  ...succeeded,
  id: 'c-777777777777', url: 'https://example.com/posts/tagged', title: 'Tagged article',
  created_at: '2026-11-22T13:00:00+08:00', path: 'Ark 工作区/collect/c-777777777777.md',
  category: '学习', tags: ['python', '环境配置'],
};

function categoriesOf(names: string[]): (url: string) => Response {
  return _url => new Response(JSON.stringify({ categories: names }));
}

it('combines the category and tag filters with the search as one AND, and all is a category of its own', async () => {
  const allCategory = {
    ...succeeded, id: 'c-888888888888', url: 'https://example.com/posts/all-cat',
    title: 'All-category article', created_at: '2026-11-22T14:00:00+08:00',
    path: 'Ark 工作区/collect/c-888888888888.md', category: 'all', tags: ['video'],
  };
  // one tag keeps its mixed-case spelling: chips filter case-insensitively, exactly
  // like the old typed input did (a chip writes the same comma-separated filter)
  const studyOne = { ...failed, category: '学习', tags: ['Python'] };
  const studyTwo = { ...initial.entries[0], category: '学习', tags: ['python', '机器学习'] };
  const h = harness(async url => {
    if (url.endsWith('/categories')) return categoriesOf(['学习', 'all'])(url);
    if (url.endsWith('/entries')) {
      return new Response(JSON.stringify({
        entries: [biliEntry, studyTwo, studyOne, allCategory], problems: [],
      }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(4); // 所有分类 = no filter
  pickCat(container, '学习');
  expect(titles(container)).toEqual(['Broken article', 'Existing article']); // newest first
  pickCat(container, 'all');
  expect(titles(container)).toEqual(['All-category article']); // the named category, not the empty state
  pickCat(container, '');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(4); // back to no filter
  pickTag(container, 'python');
  expect(titles(container)).toEqual(['Broken article', 'Existing article']); // tag chip alone
  pickCat(container, '学习'); // AND with the category
  expect(titles(container)).toEqual(['Broken article', 'Existing article']);
  pickTag(container, '机器学习'); // every active chip must be on the entry
  expect(titles(container)).toEqual(['Existing article']);
  clearTags(container);
  pickTag(container, 'Python'); // the mixed-case chip matches the same entries
  expect(titles(container)).toEqual(['Broken article', 'Existing article']);
  clearTags(container);
  search(container, '机器学习'); // tag text is searchable too (spec story 9)
  expect(titles(container)).toEqual(['Existing article']);
  search(container, 'video'); // a tag on the all-category entry
  pickCat(container, 'all');
  expect(titles(container)).toEqual(['All-category article']);
  h.views.dispose();
});

it('edits the category and tags from the detail and sends exactly the changed keys', async () => {
  let stored: Record<string, unknown> = { ...categorized };
  let lastPatch: Record<string, unknown> | null = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/categories')) return categoriesOf(['学习', '工作'])(url);
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      lastPatch = JSON.parse(String(init.body));
      const data = lastPatch as { id: string; category?: string | null; tags?: string[] };
      stored = {
        ...stored,
        ...(data.category !== undefined ? { category: data.category } : {}),
        ...(data.tags !== undefined ? { tags: data.tags } : {}),
      };
      return new Response(JSON.stringify({ entry: stored }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [stored], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Tagged article');
  // the card shows the metadata it carries
  expect(container.querySelector('.ark-collect-badge-category')!.textContent).toBe('学习');
  expect([...container.querySelectorAll('.ark-collect-badge-tag')].map(node => node.textContent))
    .toEqual(['python', '环境配置']);
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  const select = detail.querySelector('select.ark-collect-detail-category') as HTMLSelectElement;
  expect(select.value).toBe('学习');
  expect([...detail.querySelectorAll('.ark-collect-detail-tag-label')].map(node => node.textContent))
    .toEqual(['python', '环境配置']);
  // picking another category PATCHes only the category key
  pickFilter(detail, 'select.ark-collect-detail-category', '工作');
  await vi.waitFor(() => expect((detail.querySelector('select.ark-collect-detail-category') as HTMLSelectElement).value).toBe('工作'));
  expect(lastPatch).toEqual({ id: categorized.id, action: 'set_meta', category: '工作' });
  const categoryPayload = lastPatch;
  // adding a tag PATCHes only the tags key, deduped in order
  const addInput = detail.querySelector('input.ark-collect-tag-input') as HTMLInputElement;
  addInput.value = '新标签';
  (detail.querySelector('button.ark-collect-tag-add') as HTMLButtonElement).click();
  await vi.waitFor(() =>
    expect([...detail.querySelectorAll('.ark-collect-detail-tag-label')].map(node => node.textContent))
      .toEqual(['python', '环境配置', '新标签']));
  expect(lastPatch).toEqual({ id: categorized.id, action: 'set_meta', tags: ['python', '环境配置', '新标签'] });
  // removing a tag sends the remaining list
  const remove = [...detail.querySelectorAll('.ark-collect-tag-remove')]
    .find(node => node.parentElement!.textContent!.startsWith('python')) as HTMLButtonElement;
  remove.click();
  await vi.waitFor(() =>
    expect([...detail.querySelectorAll('.ark-collect-detail-tag-label')].map(node => node.textContent))
      .toEqual(['环境配置', '新标签']));
  expect(lastPatch).toEqual({ id: categorized.id, action: 'set_meta', tags: ['环境配置', '新标签'] });
  h.views.dispose();
  expect(saveResult('collect-view-meta-edit', {
    categoryPayload, tagPayloads: true, cardShowsMetadata: true,
  })).toEqual({ categoryPayload: { id: categorized.id, action: 'set_meta', category: '工作' },
    tagPayloads: true, cardShowsMetadata: true });
});

it('keeps the stored category and tags and shows the reason when a meta edit fails', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/categories')) return categoriesOf(['学习', '工作'])(url);
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      return new Response(JSON.stringify({ error: '服务正忙，请稍后再试' }), { status: 400 });
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [categorized], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Tagged article');
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  pickFilter(detail, 'select.ark-collect-detail-category', '工作');
  await vi.waitFor(() => expect(container.textContent).toContain('分类保存失败'));
  expect(container.textContent).toContain('服务正忙'); // the reason is visible next to the kept state
  expect((detail.querySelector('select.ark-collect-detail-category') as HTMLSelectElement).value)
    .toBe('学习'); // the select snapped back to the stored value, no fake saved state
  expect(container.querySelector('.ark-collect-badge-category')!.textContent).toBe('学习');
  const remove = detail.querySelector('.ark-collect-tag-remove') as HTMLButtonElement;
  remove.click();
  await vi.waitFor(() => expect(container.textContent).toContain('标签保存失败'));
  expect([...detail.querySelectorAll('.ark-collect-detail-tag-label')].map(node => node.textContent))
    .toEqual(['python', '环境配置']); // the tags are exactly as stored
  h.views.dispose();
  expect(saveResult('collect-view-meta-error', { categoryKept: true, tagsKept: true, reasonShown: true }))
    .toEqual({ categoryKept: true, tagsKept: true, reasonShown: true });
});

it('manages categories from the filter row: create, rename with entries and filter following, delete to uncategorized', async () => {
  const catsBox: { names: string[] } = { names: ['学习'] };
  // a mutable record shape: the rename/delete handlers rewrite `category` to a new
  // name or to null, exactly like the service does on the stored files
  const withMeta = (base: Record<string, unknown>, category: string | null, tags: string[]) =>
    ({ ...base, category, tags });
  const studyOne = withMeta(failed, catsBox.names[0], ['python']);
  let studyTwo = withMeta(initial.entries[0], catsBox.names[0], ['python', '机器学习']);
  let lastPayload: { method: string; body: Record<string, unknown> } | null = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/categories')) {
      if (init?.method === 'POST') {
        lastPayload = { method: 'POST', body: JSON.parse(String(init.body)) };
        catsBox.names = [...catsBox.names, (lastPayload.body as { name: string }).name];
        return new Response(JSON.stringify({ categories: catsBox.names }));
      }
      if (init?.method === 'PATCH') {
        lastPayload = { method: 'PATCH', body: JSON.parse(String(init.body)) };
        const { from, to } = lastPayload.body as { from: string; to: string };
        catsBox.names = catsBox.names.map(name => (name === from ? to : name));
        studyOne.category = to;
        studyTwo = { ...studyTwo, category: to };
        return new Response(JSON.stringify({ categories: catsBox.names }));
      }
      if (init?.method === 'DELETE') {
        lastPayload = { method: 'DELETE', body: JSON.parse(String(init.body)) };
        const { name } = lastPayload.body as { name: string };
        catsBox.names = catsBox.names.filter(item => item !== name);
        studyOne.category = null;
        studyTwo = { ...studyTwo, category: null };
        return new Response(JSON.stringify({ categories: catsBox.names }));
      }
      return categoriesOf(catsBox.names)(url);
    }
    if (url.endsWith('/entries')) {
      return new Response(JSON.stringify({ entries: [studyOne, studyTwo], problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Broken article');
  pickCat(container, '学习');
  expect(titles(container)).toEqual(['Broken article', 'Existing article']);
  (container.querySelector('button.ark-collect-manage-btn') as HTMLButtonElement).click();
  const manage = container.querySelector('.ark-collect-category-manage') as HTMLElement;
  expect(manage.hidden).toBe(false);
  // create: one POST with the typed name, the option list grows
  const newInput = manage.querySelector('input.ark-collect-category-new-input') as HTMLInputElement;
  newInput.value = '工作';
  (manage.querySelector('button.ark-collect-category-create') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(manage.textContent).toContain('工作'));
  expect(lastPayload).toEqual({ method: 'POST', body: { name: '工作' } });
  // rename: entries and the current filter follow the new name
  const row = [...manage.querySelectorAll('.ark-collect-category-row')]
    .find(item => item.textContent!.includes('学习')) as HTMLElement;
  (row.querySelector('button.ark-collect-category-rename') as HTMLButtonElement).click();
  const renameInput = manage.querySelector('input.ark-collect-category-rename-input') as HTMLInputElement;
  expect(renameInput.value).toBe('学习'); // prefilled with the old name
  renameInput.value = '研究';
  (manage.querySelector('button.ark-collect-category-save') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(manage.textContent).toContain('研究'));
  expect(lastPayload).toEqual({ method: 'PATCH', body: { from: '学习', to: '研究' } });
  await vi.waitFor(() => expect(activeCat(container)).toBe('研究')); // the filter still points at the same category
  expect(titles(container)).toEqual(['Broken article', 'Existing article']); // entries followed
  expect(container.querySelector('.ark-collect-badge-category')!.textContent).toBe('研究');
  // delete: entries fall back to uncategorized and the filter resets to 所有分类
  const doomed = [...manage.querySelectorAll('.ark-collect-category-row')]
    .find(item => item.textContent!.includes('研究')) as HTMLElement;
  (doomed.querySelector('button.ark-collect-category-delete') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('已删除分类'));
  expect(container.textContent).toContain('未分类');
  expect(lastPayload).toEqual({ method: 'DELETE', body: { name: '研究' } });
  expect(activeCat(container)).toBe(''); // 所有分类 (the empty value) is active again
  expect(titles(container)).toEqual(['Broken article', 'Existing article']); // entries survive
  expect(container.querySelector('.ark-collect-badge-category')).toBeNull(); // no category badge
  h.views.dispose();
  expect(saveResult('collect-view-category-manage', {
    lastRequest: lastPayload, filterFollowedRename: true, deleteUncategorizes: true,
  })).toEqual({ lastRequest: { method: 'DELETE', body: { name: '研究' } },
    filterFollowedRename: true, deleteUncategorizes: true });
});

// ---- issue 08: list/cards view modes, narrow detail layer, keyboard paths ----

function rows(container: HTMLElement): HTMLElement[] {
  return [...container.querySelectorAll('.ark-collect-row')] as HTMLElement[];
}

function rowTitles(container: HTMLElement): string[] {
  return rows(container).map(node => node.querySelector('.ark-collect-row-title')!.textContent);
}

function pickMode(container: HTMLElement, selector: string): void {
  (container.querySelector(selector) as HTMLButtonElement).click();
}

it('switches list and card renderers while keeping the same data, sort, filters and selection', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(library()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(4); // cards are the default mode
  const modeList = container.querySelector('button.ark-collect-mode-list') as HTMLButtonElement;
  const modeCards = container.querySelector('button.ark-collect-mode-cards') as HTMLButtonElement;
  expect(modeList.getAttribute('aria-pressed')).toBe('false');
  expect(modeCards.getAttribute('aria-pressed')).toBe('true');
  // move the selection off the first entry so a mode switch has something to preserve
  const biliCard = [...container.querySelectorAll('.ark-collect-card')]
    .find(card => card.textContent!.includes('B 站视频条目')) as HTMLElement;
  biliCard.click();
  pickMode(container, 'button.ark-collect-mode-list');
  expect(container.querySelectorAll('.ark-collect-card').length).toBe(0); // cards are replaced, not stacked
  expect(rowTitles(container)).toEqual(['Broken article', 'Done article', 'Existing article', 'B 站视频条目']); // same sort
  expect(container.querySelector('.ark-collect-card-selected')).toBe(rows(container)[3]); // shared highlight class
  // filters keep working while the list renderer is up: narrowing stays live
  pickStatus(container, 'pending');
  expect(rowTitles(container)).toEqual(['Existing article', 'B 站视频条目']);
  expect(container.querySelector('.ark-collect-card-selected')).toBe(rows(container)[1]); // bili stays selected
  pickMode(container, 'button.ark-collect-mode-cards');
  expect([...container.querySelectorAll('.ark-collect-card')]
    .map(node => node.querySelector('.ark-collect-card-title')!.textContent))
    .toEqual(['Existing article', 'B 站视频条目']); // the filter carried back into cards
  expect(selectedTitle(container)).toBe('B 站视频条目'); // and so did the selection
  expect(modeList.getAttribute('aria-pressed')).toBe('false');
  expect(modeCards.getAttribute('aria-pressed')).toBe('true');
  h.views.dispose();
});

it('renders one dense row per entry with title, status, source, time, chips and the retry affordance', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [categorized, failed], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Tagged article');
  pickMode(container, 'button.ark-collect-mode-list');
  expect(rowTitles(container)).toEqual(['Tagged article', 'Broken article']); // newest first
  const [okRow, failedRow] = rows(container);
  expect(okRow.querySelector('.ark-collect-entry-status.success')).not.toBeNull(); // status dot + label
  expect(okRow.textContent).toContain('成功');
  const mark = okRow.querySelector('.ark-collect-source-article') as HTMLElement;
  expect(mark).not.toBeNull(); // the source mark leads the row
  expect(mark.textContent).toBe('WEB');
  expect(mark.getAttribute('aria-label')).toBe('网页'); // the full source as the accessible name
  expect(okRow.querySelector('.ark-collect-badge-category')!.textContent).toBe('学习');
  expect([...okRow.querySelectorAll('.ark-collect-badge-tag')].map(node => node.textContent))
    .toEqual(['python', '环境配置']); // plain tag chips, prototype form
  expect((okRow.querySelector('.ark-collect-row-time') as HTMLElement).textContent).toBeTruthy();
  expect(okRow.querySelector('.ark-collect-retry-btn')).toBeNull(); // success needs no retry
  expect(failedRow.querySelector('.ark-collect-entry-status.failed')).not.toBeNull();
  expect(failedRow.textContent).toContain('失败');
  expect(failedRow.querySelector('.ark-collect-retry-btn')).not.toBeNull(); // failed keeps its affordance
  h.views.dispose();
});

it('opens the closeable detail layer on user selection and moves focus into the detail region', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(library()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  expect(container.classList.contains('ark-collect-detail-open')).toBe(false); // closed until the user picks
  const biliCard = [...container.querySelectorAll('.ark-collect-card')]
    .find(card => card.textContent!.includes('B 站视频条目')) as HTMLElement;
  biliCard.click();
  expect(container.classList.contains('ark-collect-detail-open')).toBe(true); // the layer flag rides the view root
  // the layer is the regular detail node: it shows the selected entry and its close affordance
  expect((container.querySelector('.ark-collect-detail-title') as HTMLElement).textContent)
    .toBe('B 站视频条目');
  const detail = container.querySelector('.ark-collect-detail') as HTMLElement;
  expect(detail.getAttribute('tabindex')).toBe('-1'); // a focus target, not a Tab-stop
  expect(dom.window.document.activeElement).toBe(detail); // the keyboard path starts inside the layer
  // and the first control a Tab reaches from there is the layer's close affordance
  expect(container.querySelector('.ark-collect-detail-close')).not.toBeNull();
  h.views.dispose();
});

it('closes the detail layer from its button and returns focus to the selected row in the list', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(library()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  pickMode(container, 'button.ark-collect-mode-list'); // the row path opens the same layer
  const biliRow = rows(container).find(node => node.textContent!.includes('B 站视频条目')) as HTMLElement;
  biliRow.click();
  expect(container.classList.contains('ark-collect-detail-open')).toBe(true);
  (container.querySelector('.ark-collect-detail-close') as HTMLButtonElement).click();
  expect(container.classList.contains('ark-collect-detail-open')).toBe(false); // back to the list
  expect(rows(container).length).toBe(4); // the list is showing again, same mode
  const back = dom.window.document.activeElement as HTMLElement;
  expect(back.getAttribute('data-entry-id')).toBe(biliEntry.id); // focus on the original entry's row
  // reopening selects the same entry: nothing about the selection moved
  rows(container).find(node => node.textContent!.includes('B 站视频条目'))!.click();
  expect((container.querySelector('.ark-collect-detail-title') as HTMLElement).textContent)
    .toBe('B 站视频条目');
  h.views.dispose();
});

it('closes the open detail layer with Escape and returns focus, and is a no-op when already closed', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(library()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  const biliCard = [...container.querySelectorAll('.ark-collect-card')]
    .find(card => card.textContent!.includes('B 站视频条目')) as HTMLElement;
  biliCard.click(); // user selection opens the layer
  expect(container.classList.contains('ark-collect-detail-open')).toBe(true);
  document.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Escape' }));
  expect(container.classList.contains('ark-collect-detail-open')).toBe(false);
  expect((dom.window.document.activeElement as HTMLElement).getAttribute('data-entry-id'))
    .toBe(biliEntry.id); // the same focus return as the close button
  // Escape with the layer closed does not move focus anywhere
  const before = dom.window.document.activeElement;
  document.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Escape' }));
  expect(dom.window.document.activeElement).toBe(before);
  // and the Escape handler does not survive disposal: with the layer open, disposing
  // then pressing Escape leaves focus where it was (a live handler would move it back
  // to the selected row)
  biliCard.click();
  const focusBefore = dom.window.document.activeElement;
  disposeMount?.();
  disposeMount = null;
  document.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Escape' }));
  expect(dom.window.document.activeElement).toBe(focusBefore); // disposed: no handler ran
  h.views.dispose();
});

it('selects a list row with Enter and shows its detail, and buttons inside the row keep working', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [categorized, failed], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Tagged article');
  pickMode(container, 'button.ark-collect-mode-list');
  const failedRow = rows(container).find(node => node.textContent!.includes('Broken article')) as HTMLElement;
  failedRow.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  // the render rebuilds rows, so identity is asserted through the entry id handle
  expect(container.querySelector('.ark-collect-card-selected')!.getAttribute('data-entry-id'))
    .toBe(failed.id); // the shared highlight class on the selected row
  expect((container.querySelector('.ark-collect-detail-title') as HTMLElement).textContent)
    .toBe('Broken article'); // the detail layer follows the keyboard selection
  // Space selects too
  rows(container)[0].dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: ' ', bubbles: true }));
  expect(container.querySelector('.ark-collect-card-selected')!.getAttribute('data-entry-id'))
    .toBe(categorized.id);
  // the row's own retry button keeps working without moving the selection: the
  // highlighted entry is still the one Space selected, not the row the button is on
  rows(container).find(node => node.textContent!.includes('Broken article'))!
    .querySelector('.ark-collect-retry-btn')!.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }));
  expect(container.querySelector('.ark-collect-card-selected')!.getAttribute('data-entry-id'))
    .toBe(categorized.id);
  h.views.dispose();
});

it('locating a duplicate selects the record without opening the narrow detail layer', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'POST') {
      return new Response(JSON.stringify({ entry: succeeded, created: false }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [succeeded], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  type(container, 'https://example.com/posts/done?utm_source=rss').click();
  await vi.waitFor(() => expect(container.textContent).toContain('已定位到原记录'));
  expect(selectedTitle(container)).toBe('Done article'); // still selected
  expect(container.classList.contains('ark-collect-detail-open')).toBe(false); // programmatic, not user
  h.views.dispose();
});

it('keeps the typed draft and the current filter when a category change fails', async () => {
  const studyOne = { ...failed, category: '学习', tags: [] };
  const h = harness(async (url, init) => {
    if (url.endsWith('/categories')) {
      if (init?.method && init.method !== 'GET') {
        return new Response(JSON.stringify({ error: '服务正忙，请稍后再试' }), { status: 400 });
      }
      return categoriesOf(['学习'])(url);
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [studyOne], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Broken article');
  pickCat(container, '学习');
  expect(titles(container)).toEqual(['Broken article']);
  (container.querySelector('button.ark-collect-manage-btn') as HTMLButtonElement).click();
  const manage = container.querySelector('.ark-collect-category-manage') as HTMLElement;
  // a refused create keeps the typed name and says why
  const newInput = manage.querySelector('input.ark-collect-category-new-input') as HTMLInputElement;
  newInput.value = '工作';
  (manage.querySelector('button.ark-collect-category-create') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('分类创建失败'));
  expect(container.textContent).toContain('服务正忙');
  expect((manage.querySelector('input.ark-collect-category-new-input') as HTMLInputElement).value)
    .toBe('工作'); // the user's input is kept, nothing pretends to be saved
  // a refused rename keeps the editor open with the typed draft
  const row = [...manage.querySelectorAll('.ark-collect-category-row')]
    .find(item => item.textContent!.includes('学习')) as HTMLElement;
  (row.querySelector('button.ark-collect-category-rename') as HTMLButtonElement).click();
  const renameInput = manage.querySelector('input.ark-collect-category-rename-input') as HTMLInputElement;
  renameInput.value = '研究';
  (manage.querySelector('button.ark-collect-category-save') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('分类改名失败'));
  expect((manage.querySelector('input.ark-collect-category-rename-input') as HTMLInputElement).value)
    .toBe('研究');
  expect(activeCat(container)).toBe('学习'); // the filter is untouched
  expect(titles(container)).toEqual(['Broken article']);
  h.views.dispose();
  expect(saveResult('collect-view-category-error', { draftKept: true, filterUntouched: true, reasonShown: true }))
    .toEqual({ draftKept: true, filterUntouched: true, reasonShown: true });
});

// ---- prototype realignment: sidebar view group with counts, tab mirror sync ----

/** The sidebar's count readout for one view id. */
function sideCount(container: HTMLElement, view: string): string {
  return (container.querySelector(`.ark-collect-side-link[data-view="${view}"] .ark-collect-side-count`) as HTMLElement)
    .textContent!;
}

const archivedDone = {
  ...succeeded, id: 'c-121212121212', title: 'Archived done', url: 'https://example.com/posts/arc-done',
  created_at: '2026-11-18T09:00:00+08:00', path: 'Ark 工作区/collect/c-121212121212.md',
  lifecycle: 'archived',
};
const archivedBroken = { ...failed, id: 'c-131313131313', title: 'Archived broken',
  url: 'https://example.com/posts/arc-broken', created_at: '2026-11-17T09:00:00+08:00',
  path: 'Ark 工作区/collect/c-131313131313.md', lifecycle: 'archived' };

it('shows the sidebar view group with counts computed from the loaded entries', async () => {
  const h = harness(async url => {
    if (url.endsWith('/categories')) return categoriesOf(['学习'])(url);
    if (url.endsWith('/entries')) {
      const study = { ...succeeded, category: '学习', tags: ['知识管理'] };
      return new Response(JSON.stringify({
        entries: [archivedEntry, discardedEntry, study, failed], problems: [],
      }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Broken article');
  // active slice: study (success) + failed; archived and discarded counted whole
  expect(sideCount(container, 'all')).toBe('2');
  expect(sideCount(container, 'pending')).toBe('0');
  expect(sideCount(container, 'processing')).toBe('0');
  expect(sideCount(container, 'success')).toBe('1');
  expect(sideCount(container, 'failed')).toBe('1');
  expect(sideCount(container, 'archived')).toBe('1');
  expect(sideCount(container, 'discarded')).toBe('1');
  // the main list is the highlighted view on load; the tab row mirrors it
  expect(container.querySelector('.ark-collect-side-link[data-view="all"]')!.getAttribute('aria-current')).toBe('true');
  expect((container.querySelector('.ark-collect-tab[data-status="all"]') as HTMLElement).classList.contains('active')).toBe(true);
  // the category group lists the vocabulary with active-entry counts
  const catItem = container.querySelector('.ark-collect-side-cat[data-category="学习"]') as HTMLElement;
  expect(catItem).not.toBeNull();
  expect((catItem.querySelector('.ark-collect-side-count') as HTMLElement).textContent).toBe('1');
  // the tag cloud aggregates the loaded entries' tags
  const tagChip = container.querySelector('.ark-collect-side-tag[data-tag="知识管理"]') as HTMLElement;
  expect(tagChip).not.toBeNull();
  expect(container.querySelector('.ark-collect-side-source[data-source="bili"]')).not.toBeNull();
  expect(container.querySelector('.ark-collect-side-source[data-source="article"]')).not.toBeNull();
  h.views.dispose();
});

it('syncs the sidebar status views and the tab row in both directions', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) return new Response(JSON.stringify(mixedLibrary()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  // sidebar 待处理: empty status slice gets its own view copy, tab 待处理 lights up
  pickView(container, 'pending');
  expect((container.querySelector('.ark-collect-tab[data-status="pending"]') as HTMLElement).classList.contains('active')).toBe(true);
  expect(container.querySelector('.ark-collect-side-link[data-view="pending"]')!.getAttribute('aria-current')).toBe('true');
  expect(container.querySelector('.ark-collect-side-link[data-view="all"]')!.getAttribute('aria-current')).toBe('false');
  expect(container.textContent).toContain('没有待处理的采集条目');
  // tab 失败: the same filter written from the tabs, sidebar 失败 highlights in return
  pickStatus(container, 'failed');
  expect(container.querySelector('.ark-collect-side-link[data-view="failed"]')!.getAttribute('aria-current')).toBe('true');
  expect((container.querySelector('.ark-collect-tab[data-status="pending"]') as HTMLElement).classList.contains('active')).toBe(false);
  expect(titles(container)).toEqual(['Broken article']);
  // tab 全部 returns to the main list's own empty status
  pickStatus(container, 'all');
  expect(container.querySelector('.ark-collect-side-link[data-view="all"]')!.getAttribute('aria-current')).toBe('true');
  expect(titles(container)).toEqual(['Broken article', 'Done article']);
  h.views.dispose();
});

it('tabs subdivide the status inside the archived and discarded views', async () => {
  const h = harness(async url => {
    if (url.endsWith('/entries')) {
      return new Response(JSON.stringify({ entries: [archivedDone, archivedBroken, succeeded], problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  pickView(container, 'archived');
  expect(titles(container)).toEqual(['Archived done', 'Archived broken']); // the whole lifecycle at 全部状态
  expect(container.querySelector('.ark-collect-side-link[data-view="archived"]')!.getAttribute('aria-current')).toBe('true');
  expect((container.querySelector('.ark-collect-tab-lifecycle[data-view="archived"]') as HTMLElement).classList.contains('active')).toBe(true);
  // the status tabs keep operating inside the archived view
  pickStatus(container, 'failed');
  expect(titles(container)).toEqual(['Archived broken']); // only the failed archived entry
  pickStatus(container, 'success');
  expect(titles(container)).toEqual(['Archived done']);
  pickStatus(container, 'all');
  expect(titles(container)).toEqual(['Archived done', 'Archived broken']);
  // and the discarded view works the same way
  pickView(container, 'discarded');
  expect(container.querySelector('.ark-collect-side-link[data-view="discarded"]')!.getAttribute('aria-current')).toBe('true');
  h.views.dispose();
});

// --- transcription status polling: the wait shows what it is waiting on ---
// The view polls the read-only status endpoint (`{"id", "job": {"state", "progress"?,
// "failure"?}}`) with one 20s timer while a pending entry carries a recorded job; the
// badge and the wait boxes relay the live state and never the transcript body (the
// endpoint strips it). Timers are fake: the view starts polling at mount and each
// advance of one period is exactly one ask.

/** The status endpoint's answer for the transcribing fixture's entry. */
const jobStatus = (job: unknown) =>
  new Response(JSON.stringify({ id: transcribing.id, job }));

const runningJob = { state: 'running', progress: { stage: '下载音频', fraction: 0.42 } };

it('polls the transcription status, shows live progress and resumes a done job once', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let polls = 0;
  let patches = 0;
  let answerResume: null | ((value: Response) => void) = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      patches += 1; // the automatic resume of the done job, through the manual path's request
      return new Promise<Response>(resolve => {
        answerResume = resolve; // held until the test lets it settle
      });
    }
    if (url.includes('/transcribe-status')) {
      polls += 1;
      if (polls === 1) return jobStatus(runningJob);
      if (polls === 2) return jobStatus({ state: 'running', progress: { stage: '排队中', fraction: null } });
      return jobStatus({ state: 'done' });
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [transcribing], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, '无字幕视频');
  expect(polls).toBe(1); // the first answer lands without waiting a full period
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-pending')!.textContent)
    .toBe('转写中：下载音频 42%'));
  const cardBadge = container.querySelector('.ark-collect-entry-status') as HTMLElement;
  expect(cardBadge.textContent).toContain('转写中'); // the badge reads the polled state
  expect(cardBadge.textContent).not.toContain('待处理');
  expect(container.querySelector('.ark-collect-detail-pending')!.textContent).toBe('转写中：下载音频 42%');
  expect(container.querySelector('.ark-collect-detail-summary')).toBeNull(); // no summary while it waits
  expect(container.querySelector('.ark-collect-note-btn')).toBeNull(); // and no note to open yet
  // one period = one ask for the whole view; a null fraction adds no percent
  const afterFirst = polls;
  vi.advanceTimersByTime(20000);
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-pending')!.textContent)
    .toBe('转写中：排队中'));
  expect(polls).toBe(afterFirst + 1);
  expect((container.querySelector('.ark-collect-entry-status') as HTMLElement).textContent)
    .toContain('转写中'); // the re-rendered badge keeps the live state
  // issue 09: the finished job resumes the summary generation on its own - exactly one
  // PATCH retry per job id; while it runs the badge and the wait box say so
  const afterSecond = polls;
  vi.advanceTimersByTime(20000);
  await vi.waitFor(() => expect(patches).toBe(1));
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-pending')!.textContent)
    .toBe('正在生成摘要…'));
  expect((container.querySelector('.ark-collect-entry-status') as HTMLElement).textContent)
    .toContain('正在生成摘要');
  // the held PATCH answers with the still-pending wait: the resuming flag clears and
  // the done text takes over, pointing at the manual retry for a failed resume
  answerResume!(new Response(JSON.stringify({ entry: transcribing })));
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-pending')!.textContent)
    .toBe('转写已完成，正在自动生成摘要；若失败可点「重试」'));
  expect((container.querySelector('.ark-collect-entry-status') as HTMLElement).textContent)
    .toContain('待重试');
  expect(container.querySelector('.ark-collect-retry-btn')).not.toBeNull(); // the retry stays
  // anti-loop: more periods keep polling the same done job and never resume it twice
  // (async advance flushes the poll round's microtasks before the next period fires)
  await vi.advanceTimersByTimeAsync(20000);
  await vi.waitFor(() => expect(polls).toBe(afterSecond + 2));
  await vi.advanceTimersByTimeAsync(20000);
  await vi.waitFor(() => expect(polls).toBe(afterSecond + 3));
  expect(patches).toBe(1);
  h.views.dispose();
  expect(saveResult('collect-view-poll-progress', {
    liveProgress: true, percentShown: true, autoResumedOnce: patches === 1, singleTimer: true,
  })).toEqual({ liveProgress: true, percentShown: true, autoResumedOnce: true, singleTimer: true });
});

it('does not start the status timer when no pending entry carries a recorded job', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let statusCalls = 0;
  const h = harness(async url => {
    if (url.includes('/transcribe-status')) {
      statusCalls += 1;
      return jobStatus(runningJob);
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify(library()));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  expect(container.textContent).toContain('待处理'); // pending entries render as before
  vi.advanceTimersByTime(60000); // three periods: nothing polls, no timer was started
  await Promise.resolve();
  expect(statusCalls).toBe(0); // a pending entry without a recorded job has nothing to ask
  h.views.dispose();
});

it('stops polling the transcription status after the view is disposed', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let statusCalls = 0;
  const h = harness(async url => {
    if (url.includes('/transcribe-status')) {
      statusCalls += 1;
      return jobStatus(runningJob);
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [transcribing], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, '无字幕视频');
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-pending')!.textContent)
    .toBe('转写中：下载音频 42%')); // the first round has fully landed before the dispose
  const afterFirst = statusCalls;
  disposeMount?.();
  disposeMount = null;
  h.views.dispose();
  vi.advanceTimersByTime(60000);
  await Promise.resolve();
  expect(statusCalls).toBe(afterFirst); // the timer is gone: no further ask
});

it('a failed or lost job reads as plain 待处理 again and says so in the wait box', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let polls = 0;
  const h = harness(async url => {
    if (url.includes('/transcribe-status')) {
      polls += 1;
      return jobStatus(polls === 1 ? { state: 'failed', failure: '替身转写失败' } : { state: 'lost' });
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [transcribing], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, '无字幕视频');
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-pending')!.textContent)
    .toBe('转写失败：替身转写失败，可重试'));
  expect((container.querySelector('.ark-collect-entry-status') as HTMLElement).textContent)
    .toContain('待处理'); // a failed job is the data status again
  vi.advanceTimersByTime(20000);
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-pending')!.textContent)
    .toBe('转写任务已丢失（服务重启过），点「重试」重新开始'));
  expect((container.querySelector('.ark-collect-entry-status') as HTMLElement).textContent)
    .toContain('待处理'); // and so is a lost one
  expect(container.querySelector('.ark-collect-detail-pending')!.textContent)
    .toBe('转写任务已丢失（服务重启过），点「重试」重新开始');
  h.views.dispose();
  expect(saveResult('collect-view-poll-failed-lost', { failedReason: true, lostHint: true }))
    .toEqual({ failedReason: true, lostHint: true });
});

it('a failed poll keeps the last shown state and raises no error row', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let polls = 0;
  const h = harness(async url => {
    if (url.includes('/transcribe-status')) {
      polls += 1;
      return polls === 1 ? jobStatus(runningJob)
        : new Response(JSON.stringify({ error: 'service restarted' }), { status: 500 });
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [transcribing], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, '无字幕视频');
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-pending')!.textContent)
    .toBe('转写中：下载音频 42%'));
  vi.advanceTimersByTime(20000);
  await vi.waitFor(() => expect(polls).toBe(2)); // the failing round happened
  expect(container.querySelector('.ark-collect-card-pending')!.textContent)
    .toBe('转写中：下载音频 42%'); // the last shown state stays
  expect(container.querySelector('.ark-collect-problem')!.textContent).toBe(''); // no error row
  expect(container.textContent).not.toContain('service restarted');
  h.views.dispose();
});

// --- issue 09: the automatic resume lands the summary; templates ride the submission ---

it('resumes a finished transcription on its own once and lands the summary', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let patches = 0;
  let answerResume: null | ((value: Response) => void) = null;
  const spent = { ...succeeded, transcribe_job: '0a1b2c3d' }; // the spent job stays as provenance
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      patches += 1;
      expect(JSON.parse(String(init.body))).toEqual({ id: transcribing.id, action: 'retry' });
      return new Promise<Response>(resolve => {
        answerResume = resolve; // held so the wait state stays inspectable
      });
    }
    if (url.endsWith('/entries')) {
      return new Response(JSON.stringify({ entries: [patches ? spent : transcribing], problems: [] }));
    }
    if (url.includes('/transcribe-status')) return jobStatus({ state: 'done' });
    throw Error(url);
  });
  const container = await mounted(h, '无字幕视频');
  // the mount-time poll races the first assertion: the wait box either still shows the
  // service's message or already reads the automatic resume (whose PATCH is held here)
  expect(['本地转写已启动（任务 0a1b2c3d），完成后重试生成摘要', '正在生成摘要…'])
    .toContain(container.querySelector('.ark-collect-card-pending')!.textContent);
  await vi.waitFor(() => expect(patches).toBe(1)); // the poll saw done and resumed by itself
  answerResume!(new Response(JSON.stringify({ entry: spent })));
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-summary')!.textContent)
    .toBe(spent.summary)); // the terminal answer is what the view shows
  expect(container.querySelector('.ark-collect-card-pending')).toBeNull();
  expect(container.querySelector('.ark-collect-retry-btn')).toBeNull(); // success needs no retry
  expect(container.querySelector('.ark-collect-note-btn')!.textContent).toBe('打开笔记');
  await vi.advanceTimersByTimeAsync(20000);
  await vi.waitFor(() => expect(patches).toBe(1)); // one resume per job id: never a loop
  await vi.advanceTimersByTimeAsync(20000);
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-summary')!.textContent)
    .toBe(spent.summary));
  h.views.dispose();
  expect(saveResult('collect-view-auto-resume', { resumedOnce: patches === 1, summaryShown: true }))
    .toEqual({ resumedOnce: true, summaryShown: true });
});

it('a failed automatic resume lands the reason and keeps the manual retry', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let patches = 0;
  const broken = { ...transcribing, status: 'failed', summary: null, note_path: null,
    error: '摘要生成失败：模型的摘要缺少按模板填写的笔记正文' };
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      patches += 1;
      return new Response(JSON.stringify({ entry: broken }));
    }
    if (url.endsWith('/entries')) {
      return new Response(JSON.stringify({ entries: [patches ? broken : transcribing], problems: [] }));
    }
    if (url.includes('/transcribe-status')) return jobStatus({ state: 'done' });
    throw Error(url);
  });
  const container = await mounted(h, '无字幕视频');
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-error')!.textContent)
    .toBe(`失败原因：${broken.error}`)); // the terminal failed answer lands with its reason
  expect(container.querySelector('.ark-collect-card-summary')).toBeNull();
  const retry = container.querySelector('.ark-collect-retry-btn') as HTMLButtonElement;
  expect(retry.textContent).toBe('重试'); // the explicit path stays available
  retry.click();
  await vi.waitFor(() => expect(patches).toBe(2)); // the user's own retry goes through as before
  await vi.advanceTimersByTimeAsync(60000);
  await vi.waitFor(() => expect(patches).toBe(2)); // the failed job id never auto-resumes again
  h.views.dispose();
  expect(saveResult('collect-view-auto-resume-failed', { reasonShown: true, manualRetryKept: true }))
    .toEqual({ reasonShown: true, manualRetryKept: true });
});

it('a restarted transcription resumes again under its new job id', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let patches = 0;
  // the first resume restarts the transcription (a new job id, still pending); the new
  // job finishing is a legal second resume - the set is keyed by job id, not entry
  const restarted = { ...transcribing, transcribe_job: 'd4e5f6a7b8c9',
    error: '上次转写未完成（任务没有返回可用文本）；已重新启动（任务 d4e5f6a7b8c9），完成后重试生成摘要' };
  const spent = { ...succeeded, transcribe_job: 'd4e5f6a7b8c9' };
  const h = harness(async (url, init) => {
    if (url.endsWith('/entries') && init?.method === 'PATCH') {
      patches += 1;
      return new Response(JSON.stringify({ entry: patches === 1 ? restarted : spent }));
    }
    if (url.endsWith('/entries')) {
      const entry = patches === 0 ? transcribing : (patches === 1 ? restarted : spent);
      return new Response(JSON.stringify({ entries: [entry], problems: [] }));
    }
    if (url.includes('/transcribe-status')) return jobStatus({ state: 'done' });
    throw Error(url);
  });
  const container = await mounted(h, '无字幕视频');
  await vi.waitFor(() => expect(patches).toBe(1)); // the old job's done -> one resume
  await vi.waitFor(() => expect(container.textContent).toContain('d4e5f6a7b8c9')); // the restart landed
  vi.advanceTimersByTime(20000);
  await vi.waitFor(() => expect(patches).toBe(2)); // the new job's done -> its own resume
  await vi.waitFor(() => expect(container.querySelector('.ark-collect-card-summary')!.textContent)
    .toBe(spent.summary));
  h.views.dispose();
  expect(saveResult('collect-view-auto-resume-restart', { resumedPerJob: patches === 2 }))
    .toEqual({ resumedPerJob: true });
});

// --- issue 09: the capture bar's template select ---

it('lists the service templates, defaults to 简要摘要 and sends the chosen one', async () => {
  let posted: Record<string, unknown> | null = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/templates')) {
      return new Response(JSON.stringify({ templates: [
        { name: '简要摘要', description: '快速留档：一句话摘要、要点与追问' },
        { name: '详细学习笔记', description: null }] }));
    }
    if (url.endsWith('/entries') && init?.method === 'POST') {
      posted = JSON.parse(String(init.body));
      return new Response(JSON.stringify({ entry: succeeded, created: true }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [succeeded], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  const select = container.querySelector('select.ark-collect-template') as HTMLSelectElement;
  expect([...select.options].map(item => item.value)).toEqual(['简要摘要', '详细学习笔记']);
  expect(select.value).toBe('简要摘要'); // the documented default
  type(container, 'https://example.com/posts/first').click();
  await vi.waitFor(() => expect(posted).not.toBeNull());
  expect(posted!.template).toBe('简要摘要'); // the default rides the POST
  // the second submission waits for the first pipeline's button release, then the
  // chosen template rides instead
  await vi.waitFor(() => expect((container.querySelector('button.ark-collect-submit') as HTMLButtonElement)
    .disabled).toBe(false));
  select.value = '详细学习笔记';
  type(container, 'https://example.com/posts/second').click();
  await vi.waitFor(() => expect((posted as Record<string, unknown>).template).toBe('详细学习笔记'));
  h.views.dispose();
  expect(saveResult('collect-view-template-select', { listed: true, defaultFirst: true, payloadRides: true }))
    .toEqual({ listed: true, defaultFirst: true, payloadRides: true });
});

it('a failed template read keeps the default dropdown and submissions keep working', async () => {
  let posted: Record<string, unknown> | null = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/templates')) return new Response(JSON.stringify({ error: 'boom' }), { status: 500 });
    if (url.endsWith('/entries') && init?.method === 'POST') {
      posted = JSON.parse(String(init.body));
      return new Response(JSON.stringify({ entry: succeeded, created: true }));
    }
    if (url.endsWith('/entries')) return new Response(JSON.stringify({ entries: [succeeded], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Done article');
  const select = container.querySelector('select.ark-collect-template') as HTMLSelectElement;
  expect([...select.options].map(item => item.value)).toEqual(['简要摘要']); // the fallback stays usable
  type(container, 'https://example.com/posts/fallback').click();
  await vi.waitFor(() => expect(posted).not.toBeNull());
  expect(posted!.template).toBe('简要摘要'); // submissions keep working with the default
  h.views.dispose();
  expect(saveResult('collect-view-template-failure', { defaultKept: true, submissionsKept: true }))
    .toEqual({ defaultKept: true, submissionsKept: true });
});
