import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';
import { afterEach, expect, it, vi } from 'vitest';
import { PluginViews } from '../pluginViews';
import { saveResult } from './fixtures/result';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
vi.stubGlobal('document', dom.window.document);
afterEach(() => dom.window.document.body.replaceChildren());

const taskAsset = `const KEYWORD_UNICODE = {"fold":{},"whitespace":" "};\n${readFileSync(
  new URL('../../../../plugins/tasks/view.js', import.meta.url), 'utf8')}`;

it('loads the real tasks asset, renders Markdown records, opens notes and removes disabled views', async () => {
  let enabled = true;
  let title = 'Read handwritten task';
  const openNote = vi.fn();
  const fetcher = vi.fn(async (url: string, options?: RequestInit) => {
    expect(new Headers(options?.headers).get('Authorization')).toBe('Bearer secret');
    if (url.endsWith('/v1/plugins')) return new Response(JSON.stringify({ plugins: [
      { name: 'tasks', state: enabled ? 'enabled' : 'disabled', version: '0.1.0', error: null,
        trusted: true, view: enabled ? '/v1/plugins/tasks/assets/view.js' : null },
    ], trust_notice: 'trusted code' }));
    if (url.endsWith('/assets/view.js')) return new Response(taskAsset);
    if (url.endsWith('/tasks/tasks')) return new Response(JSON.stringify({ tasks: [
      { id: 'one', title, status: 'doing', due_at: null, path: 'Ark 工作区/tasks/one.md' },
    ], problems: [] }));
    throw Error(url);
  });
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), openNote,
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  await views.refresh();
  expect(views.views.map(v => v.id)).toEqual(['plugin:tasks/board']);
  const container = dom.window.document.createElement('div');
  dom.window.document.body.append(container);
  const dispose = views.views[0]!.mount(container);
  await vi.waitFor(() => expect(container.textContent).toContain(title));
  expect(container.textContent).toContain('待办');
  expect(container.textContent).toContain('已完成');
  const card = [...container.querySelectorAll('button')].find(b => b.textContent === title)!;
  card.click();
  expect(openNote).toHaveBeenCalledWith('Ark 工作区/tasks/one.md');
  title = 'Edited in Markdown';
  // the refresh button re-reads the authoritative list (the toolbar now carries the
  // oi-02 filter chips before it, so the first button is no longer the refresh one)
  (container.querySelector('.ark-tasks-refresh') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain(title));
  enabled = false;
  await views.refresh();
  expect(views.views).toEqual([]);
  dispose?.();
  views.dispose();
});

it('keeps loading views when the platform requires fetch to be called on the global object', async () => {
  // Chromium (real Obsidian) throws "Illegal invocation" when fetch is invoked detached
  // from the global object; jsdom/Node fetch does not, so the default fetcher binding
  // must be exercised against the platform contract, not just an injected test double.
  const strictFetch = function (this: unknown, url: RequestInfo | URL, _init?: RequestInit) {
    if (this !== globalThis && this !== undefined && this !== null) {
      throw new TypeError("Failed to execute 'fetch' on 'Window': Illegal invocation");
    }
    const target = String(url);
    if (target.endsWith('/v1/plugins')) return Promise.resolve(new Response(JSON.stringify({ plugins: [
      { name: 'tasks', state: 'enabled', version: '0.1.0', error: null, view: '/v1/plugins/tasks/assets/view.js' },
    ] })));
    if (target.endsWith('/assets/view.js')) return Promise.resolve(new Response(taskAsset));
    return Promise.reject(Error(target));
  } as typeof fetch;
  vi.stubGlobal('fetch', strictFetch);
  try {
    const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(),
      undefined, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
    await views.refresh();
    expect(views.error).toBe('');
    expect(views.statuses[0]?.error).toBeNull();
    expect(views.views.map(v => v.id)).toEqual(['plugin:tasks/board']);
  } finally {
    vi.unstubAllGlobals();
  }
});

it('rolls back views registered before a frontend setup failure', async () => {
  const fetcher = vi.fn(async (url: string) => new Response(url.endsWith('/v1/plugins')
    ? JSON.stringify({ plugins: [{ name: 'bad', state: 'enabled', view: '/v1/plugins/bad/assets/view.js' }] })
    : `export function setup(ctx) {ctx.registerView({id:'leak',label:'Bad',icon:'x',mount(){}});throw Error('setup failed');}`));
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(),
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  await views.refresh();
  expect(views.views).toEqual([]);
  expect(views.statuses[0]?.error).toContain('setup failed');
});

it('retries a failed frontend asset on the next refresh of the same catalog', async () => {
  let available = false;
  const fetcher = vi.fn(async (url: string) => {
    if (url.endsWith('/v1/plugins')) return new Response(JSON.stringify({ plugins: [
      { name: 'tasks', state: 'enabled', version: '0.1.0', error: null, view: '/v1/plugins/tasks/assets/view.js' },
    ] }));
    return new Response(available ? taskAsset : '', { status: available ? 200 : 503 });
  });
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(),
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  await views.refresh();
  expect(views.views).toEqual([]);
  expect(views.statuses[0]?.error).toContain('503');
  const failed = { views: views.views.map(v => v.id), unavailable: views.statuses[0]?.error?.includes('503') };
  available = true;
  await views.refresh();
  expect(views.views.map(v => v.id)).toEqual(['plugin:tasks/board']);
  expect(views.statuses[0]?.error).toBeNull();
  const requests = fetcher.mock.calls.length;
  await views.refresh();
  expect(saveResult('plugin-asset-recovery', {
    failed, recoveredViews: views.views.map(v => v.id), recoveredError: views.statuses[0]?.error,
    unchangedDirectoryRequests: fetcher.mock.calls.length - requests,
    assetRequests: fetcher.mock.calls.filter(([url]) => url.endsWith('/assets/view.js')).length,
  })).toEqual({ failed: { views: [], unavailable: true }, recoveredViews: ['plugin:tasks/board'],
    recoveredError: null, unchangedDirectoryRequests: 1, assetRequests: 2 });
  views.dispose();
});

it('removes every registered view even when a plugin cleanup throws', async () => {
  const fetcher = vi.fn(async (url: string) => new Response(url.endsWith('/v1/plugins')
    ? JSON.stringify({ plugins: ['healthy', 'bad'].map(name =>
      ({ name, state: 'enabled', view: `/v1/plugins/${name}/assets/view.js` })) })
    : `export function setup(ctx) {ctx.registerView({id:'board',label:'Board',icon:'x',mount(){}});
      return () => {${url.includes('/bad/') ? "throw Error('cleanup failed')" : ''}};}`));
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(),
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  await views.refresh();
  expect(views.views).toHaveLength(2);
  expect(() => views.dispose()).not.toThrow();
  expect(views.views).toEqual([]);
});

it('passes attachToChat to a plugin setup and forwards well-formed items only', async () => {
  const received: unknown[] = [];
  const fetcher = vi.fn(async (url: string) => new Response(url.endsWith('/v1/plugins')
    ? JSON.stringify({ plugins: [{ name: 'collect', state: 'enabled', view: '/v1/plugins/collect/assets/view.js' }] })
    : `export function setup(ctx) {
        ctx.attachToChat({ kind: 'collect', id: ' c-9 ', title: ' 条目标题 ', junk: 'dropped' });
        ctx.attachToChat({ title: '没有 kind 的条目' });
        ctx.attachToChat('not an object');
      }`));
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(),
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  views.onAttachToChat = item => received.push(item);
  await views.refresh();

  // The card the shell receives is plain text: kind kept, fields trimmed, junk dropped.
  expect(received).toEqual([{ kind: 'collect', id: 'c-9', title: '条目标题' }]);
  views.dispose();
});

it('keeps a view’s reveal hook, so a routed notice can position it', async () => {
  const fetcher = vi.fn(async (url: string) => new Response(url.endsWith('/v1/plugins')
    ? JSON.stringify({ plugins: [{ name: 'gardener', state: 'enabled', view: '/v1/plugins/gardener/assets/view.js' }] })
    : `export function setup(ctx) {
        ctx.registerView({id:'workbench',label:'知识园丁',icon:'sprout',mount(){},
          reveal(target) { globalThis.__revealed = target; }});
      }`));
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(),
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  await views.refresh();
  const view = views.views.find(v => v.id === 'plugin:gardener/workbench')!;
  view.reveal?.({ job: 'job-1' });
  expect((globalThis as { __revealed?: unknown }).__revealed).toEqual({ job: 'job-1' });
  delete (globalThis as { __revealed?: unknown }).__revealed;
  views.dispose();
});

it('stops offering the chat hook after the plugin goes away', async () => {  let enabled = true;
  let calls = 0;
  const fetcher = vi.fn(async (url: string) => {
    if (url.endsWith('/v1/plugins')) {
      return new Response(JSON.stringify({ plugins: [{ name: 'collect', state: enabled ? 'enabled' : 'disabled',
        view: enabled ? '/v1/plugins/collect/assets/view.js' : null }] }));
    }
    if (url.endsWith('/assets/view.js')) {
      return new Response(`export function setup(ctx) {ctx.attachToChat({ kind: 'collect', id: 'c-1' });}`);
    }
    throw Error(url);
  });
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(),
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  views.onAttachToChat = () => { calls += 1; };
  await views.refresh();
  expect(calls).toBe(1);

  enabled = false;
  await views.refresh();
  expect(views.views).toEqual([]);
  // The setup that offered the card is gone with the view; no stray offers arrive afterwards.
  expect(calls).toBe(1);
  views.dispose();
});
