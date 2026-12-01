import { JSDOM } from 'jsdom';
import { afterEach, expect, it, vi } from 'vitest';
import { notificationElement, viewTargetOf } from '../notifications';
import { PluginViews } from '../pluginViews';
import { saveResult } from './fixtures/result';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
vi.stubGlobal('document', dom.window.document);
afterEach(() => dom.window.document.body.replaceChildren());

const reminder = { id: 't-one@2026-11-20T09:00:00+08:00', body: '任务「交付评审」已到截止时间（2026-11-20T09:00:00+08:00）', path: 'Ark 工作区/tasks/t-one.md' };

it('shows the reminder body and its openable location, and opens the note on click', () => {
  const openNote = vi.fn();
  const element = notificationElement(reminder, openNote);
  expect(element.textContent).toContain('交付评审');
  expect(element.textContent).toContain('2026-11-20T09:00:00+08:00');
  const location = element.querySelector('button.ark-notification-location') as HTMLButtonElement;
  expect(location.textContent).toBe('Ark 工作区/tasks/t-one.md');
  location.click();
  expect(openNote).toHaveBeenCalledWith('Ark 工作区/tasks/t-one.md');
  expect(saveResult('notification-element', {
    bodyShown: true, offsetShown: true, locationShown: true, opensNote: openNote.mock.calls.length === 1,
  })).toEqual({ bodyShown: true, offsetShown: true, locationShown: true, opensNote: true });
});

it('shows the body without a location affordance when the notification has no path', () => {
  const element = notificationElement({ id: 'x', body: '普通通知正文', path: null }, vi.fn());
  expect(element.textContent).toContain('普通通知正文');
  expect(element.querySelector('button')).toBeNull();
});

// Ticket 07: a notification whose location names a plugin view opens that view positioned at
// what it points to, instead of asking the workspace for a note with that name.
const page = 'ark://plugin/gardener/workbench?job=job-1';

it('routes a plugin-view location to the view handler and never to openNote', () => {
  const openNote = vi.fn();
  const openView = vi.fn();
  const element = notificationElement({ id: 'g:1', body: '整理完成', path: page }, openNote, openView);
  const location = element.querySelector('button.ark-notification-location') as HTMLButtonElement;
  location.click();

  expect(openView).toHaveBeenCalledWith('plugin:gardener/workbench', { job: 'job-1' });
  expect(openNote).not.toHaveBeenCalled();
  expect(saveResult('notification-element-view', {
    routed: openView.mock.calls, openedAsNote: openNote.mock.calls.length,
    labelIsNotTheRawUrl: !String(location.textContent).includes('ark://'),
  })).toEqual({
    routed: [['plugin:gardener/workbench', { job: 'job-1' }]],
    openedAsNote: 0,
    labelIsNotTheRawUrl: true,
  });
});

it('keeps the two-argument form opening a note even for a plugin-view location', () => {
  // The old behaviour is what plugins/tasks and any other receiver still get: a shell that
  // knows nothing about view routing falls back to the one thing it can do.
  const openNote = vi.fn();
  const element = notificationElement({ id: 'g:2', body: '整理完成', path: page }, openNote);
  (element.querySelector('button.ark-notification-location') as HTMLButtonElement).click();
  expect(openNote).toHaveBeenCalledWith(page);
});

it('reads a view target only from a well-formed ark://plugin location', () => {
  expect(viewTargetOf('ark://plugin/gardener/workbench?job=job-1'))
    .toEqual({ viewId: 'plugin:gardener/workbench', payload: { job: 'job-1' } });
  expect(viewTargetOf('Ark 工作区/tasks/one.md')).toBeNull();
  expect(viewTargetOf('ark://plugin/only-a-plugin')).toBeNull();
  expect(viewTargetOf(null)).toBeNull();
  expect(viewTargetOf('')).toBeNull();
});

function harness(notifications: unknown, options: {
  flagged?: boolean; state?: string; failFetch?: boolean; asset?: string;
} = {}) {
  const sink = vi.fn();
  const urls: string[] = [];
  const posts: string[] = [];
  const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
    urls.push(url);
    if (url.endsWith('/v1/plugins')) {
      return new Response(JSON.stringify({ plugins: [
        { name: 'tasks', state: options.state ?? 'enabled', version: '0.1.0', error: null, trusted: true,
          settings: false, notifications: options.flagged ?? true,
          view: options.asset ? '/v1/plugins/tasks/assets/view.js' : null },
      ] }));
    }
    if (options.asset && url.endsWith('/assets/view.js')) return new Response(options.asset);
    if (url.endsWith('/notifications') && init?.method === 'POST') {
      posts.push(String(JSON.parse(String(init.body)).id));
      return new Response(JSON.stringify({ id: JSON.parse(String(init.body)).id, state: 'confirmed' }));
    }
    if (url.endsWith('/notifications')) {
      if (options.failFetch) return new Response(JSON.stringify({ error: 'boom' }), { status: 500 });
      return new Response(JSON.stringify({ notifications }));
    }
    throw Error(url);
  });
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(),
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  views.onNotification = sink;
  return { views, sink, urls, posts, fetcher };
}

it('delivers each pending notification once per id, confirms receipt and dedups repeats', async () => {
  const pending = [reminder, { id: 't-two@2026-11-20T18:00:00+08:00', body: '任务「第二项」已到截止时间（2026-11-20T18:00:00+08:00）', path: 'Ark 工作区/tasks/t-two.md' }];
  const { views, sink, posts, fetcher } = harness(pending);
  await views.refresh();
  expect(sink.mock.calls.map(call => call[0].id)).toEqual(pending.map(record => record.id));
  expect(posts).toEqual(pending.map(record => record.id));  // receipt confirmed per displayed id
  expect(fetcher.mock.calls.filter(([url, init]) => url.endsWith('/notifications') &&
    init?.method !== 'POST').length).toBe(1);

  // the same id is never displayed twice, even when the server still lists it pending,
  // but the receipt is retried on later cycles until the confirmation lands
  await views.refresh();
  expect(sink.mock.calls.length).toBe(pending.length);
  expect(posts).toEqual([...pending.map(record => record.id), ...pending.map(record => record.id)]);
  expect(saveResult('notification-receiver-dedup', {
    delivered: sink.mock.calls.map(call => call[0].id),
    confirms: posts,
    redeliveredAfterRepeatPoll: sink.mock.calls.length > pending.length,
    confirmsRetriedWhilePending: posts.length === pending.length * 2,
  })).toEqual({
    delivered: pending.map(record => record.id),
    confirms: [...pending.map(record => record.id), ...pending.map(record => record.id)],
    redeliveredAfterRepeatPoll: false,
    confirmsRetriedWhilePending: true,
  });
  views.dispose();
});

it('redelivers an unconfirmed reminder after a reconnect and confirms it again', async () => {
  // first session: the reminder is shown and its receipt is confirmed
  const session = harness([reminder]);
  await session.views.refresh();
  expect(session.sink.mock.calls.map(call => call[0].id)).toEqual([reminder.id]);
  expect(session.posts).toEqual([reminder.id]);

  // the receiver went away before the confirmation landed: the reconnect shows the same
  // stable identity again from the authoritative record and confirms once more
  const reconnect = harness([reminder]);
  await reconnect.views.refresh();
  expect(reconnect.sink.mock.calls.map(call => call[0].id)).toEqual([reminder.id]);
  expect(reconnect.posts).toEqual([reminder.id]);

  // a confirmed receipt is not served again, so a later reconnect shows nothing
  const settled = harness([]);
  await settled.views.refresh();
  expect(settled.sink).not.toHaveBeenCalled();
  expect(saveResult('notification-receiver-reconnect', {
    firstSession: session.sink.mock.calls.length,
    reconnectShowsAgain: reconnect.sink.mock.calls.map(call => call[0].id),
    confirmedNotShownAgain: settled.sink.mock.calls.length,
  })).toEqual({
    firstSession: 1,
    reconnectShowsAgain: [reminder.id],
    confirmedNotShownAgain: 0,
  });
  for (const { views } of [session, reconnect, settled]) views.dispose();
});

it('polls only enabled plugins the catalog flags as a notification channel', async () => {
  const { views, sink, urls } = harness([reminder], { flagged: false });
  await views.refresh();
  expect(urls.filter(url => url.includes('/notifications'))).toEqual([]);
  expect(sink).not.toHaveBeenCalled();

  const disabled = harness([reminder], { flagged: true, state: 'disabled' });
  await disabled.views.refresh();
  expect(disabled.urls.filter(url => url.includes('/notifications') && !url.endsWith('/v1/plugins'))).toEqual([]);
  expect(disabled.sink).not.toHaveBeenCalled();
  disabled.views.dispose();
  expect(saveResult('notification-receiver-flag', { unflaggedPolled: false, disabledPolled: false }))
    .toEqual({ unflaggedPolled: false, disabledPolled: false });
});

it('tolerates a failing poll without disturbing the rest of the refresh', async () => {
  const asset = 'export function setup(ctx) {ctx.registerView({id:"board",label:"B",icon:"x",mount(){}});}';
  const { views, sink } = harness([reminder], { failFetch: true, asset });
  await views.refresh();
  expect(views.views.map(view => view.id)).toEqual(['plugin:tasks/board']);  // views still load
  expect(sink).not.toHaveBeenCalled();
  views.dispose();
  expect(saveResult('notification-receiver-failure', { viewsLoaded: true, sinkCalled: false }))
    .toEqual({ viewsLoaded: true, sinkCalled: false });
});
