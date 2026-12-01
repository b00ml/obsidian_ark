import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';
import { afterEach, expect, it, vi } from 'vitest';
import { ArkMainView } from '../mainView';
import { AnnotationOpenCounts } from '../annotationsCache';
import { PluginViews } from '../pluginViews';
import { DEFAULT_SETTINGS } from '../settings';
import { Setting } from './fixtures/obsidian';
import { saveResult } from './fixtures/result';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
vi.stubGlobal('document', dom.window.document);
vi.stubGlobal('window', dom.window);
type Options = { cls?: string | string[]; text?: string; attr?: Record<string, string> };
Object.assign(dom.window.Element.prototype, {
  empty(this: Element) { this.replaceChildren(); },
  addClass(this: Element, ...names: string[]) { this.classList.add(...names); },
  toggleClass(this: Element, name: string, enabled: boolean) { this.classList.toggle(name, enabled); },
  setText(this: Element, text: string) { this.textContent = text; },
  createEl(this: Element, tag: string, options: Options = {}) {
    const el = document.createElement(tag);
    if (options.cls) el.className = [options.cls].flat().join(' ');
    if (options.text) el.textContent = options.text;
    for (const [key, value] of Object.entries(options.attr ?? {})) el.setAttribute(key, value);
    this.append(el);
    return el;
  },
  createDiv(this: Element, options?: Options) { return this.createEl('div', options); },
  createSpan(this: Element, options?: Options) { return this.createEl('span', options); },
});
afterEach(() => { dom.window.document.body.replaceChildren(); vi.restoreAllMocks(); });

/* The settings tab renders Obsidian's Setting form; chainable no-op components keep the shell
   test focused on the content container instead of the form controls it mounts. */
type StubComponent = Record<string, unknown> & { inputEl: HTMLInputElement };
function stubComponent(): StubComponent {
  const target = { inputEl: document.createElement('input') } as StubComponent;
  let proxy!: StubComponent;
  proxy = new Proxy(target, {
    get(obj, prop) {
      const key = prop as string;
      if (key in obj) return obj[key];
      return (...args: unknown[]) => {
        if (typeof args[0] === 'function' && /^(addText|addTextArea|addSearch|addToggle|addSlider|addDropdown|addColorPicker|addExtraButton|addButton|addMomentFormat)$/.test(String(prop))) {
          (args[0] as (component: StubComponent) => void)(stubComponent());
        }
        return proxy;
      };
    },
    set(obj, prop, value) { obj[prop as string] = value; return true; },
  });
  return proxy;
}
Object.assign(Setting.prototype, {
  setName() { return this; },
  setDesc() { return this; },
  setClass() { return this; },
  setTooltip() { return this; },
  addText(cb: (c: StubComponent) => void) { cb(stubComponent()); return this; },
  addTextArea(cb: (c: StubComponent) => void) { cb(stubComponent()); return this; },
  addToggle(cb: (c: StubComponent) => void) { cb(stubComponent()); return this; },
  addSlider(cb: (c: StubComponent) => void) { cb(stubComponent()); return this; },
  addDropdown(cb: (c: StubComponent) => void) { cb(stubComponent()); return this; },
  addColorPicker(cb: (c: StubComponent) => void) { cb(stubComponent()); return this; },
  addExtraButton(cb: (c: StubComponent) => void) { cb(stubComponent()); return this; },
  addButton(cb: (c: StubComponent) => void) { cb(stubComponent()); return this; },
});

it('keeps an unsent draft and one chat lifecycle across failed plugin catalog polls', async () => {
  const interval = vi.spyOn(window, 'setInterval');
  const workspace = { on: vi.fn(), offref: vi.fn(), getActiveFile: () => null };
  const vault = { on: vi.fn(), getName: () => 'test' };
  const views = new PluginViews(() => DEFAULT_SETTINGS, vi.fn(), async () => new Response('', { status: 503 }));
  const view = new ArkMainView({ app: { workspace, vault } } as never, {
    settings: DEFAULT_SETTINGS, pluginViews: views, mcp: vi.fn(), rememberSession: vi.fn(),
  } as never);
  document.body.append(view.containerEl);
  await view.onOpen();
  await vi.waitFor(() => expect(views.error).toContain('503'));
  const input = view.containerEl.querySelector('textarea')!;
  input.value = 'Unsaved thought';
  await views.refresh();
  await views.refresh();
  expect(saveResult('plugin-refresh-draft', {
    sameTextarea: view.containerEl.querySelector('textarea') === input,
    draft: input.value, timers: interval.mock.calls.length,
    workspaceListeners: workspace.on.mock.calls.length, vaultListeners: vault.on.mock.calls.length,
    // 4 workspace + 2 vault: the chat context bar and the 批注 tab each follow the same three
    // events (file-open, active-leaf-change, rename), and neither may depend on the other.
  })).toEqual({ sameTextarea: true, draft: 'Unsaved thought', timers: 1, workspaceListeners: 4, vaultListeners: 2 });
  await view.onClose();
  views.dispose();
});

it('scrolls plugin view tabs and keeps the base tabs internally scrolling', async () => {
  // The plugin ships styles.css next to main.js; cascade it so the container's computed
  // overflow reflects what Obsidian actually applies.
  const head = dom.window.document.head;
  if (!head.querySelector('style[data-ark-shell-styles]')) {
    const style = dom.window.document.createElement('style');
    style.setAttribute('data-ark-shell-styles', '');
    style.textContent = readFileSync(new URL('../../styles.css', import.meta.url), 'utf8');
    head.append(style);
  }
  const views = new PluginViews(() => DEFAULT_SETTINGS, vi.fn(), async (url: string) => new Response(
    url.endsWith('/v1/plugins')
      ? JSON.stringify({ plugins: [
        { name: 'tasks', state: 'enabled', version: '0.1.0', error: null, view: '/v1/plugins/tasks/assets/view.js' },
      ] })
      : `export function setup(ctx) {ctx.registerView({id:'board',label:'Tasks',icon:'list',mount(){}});}`,
  ), source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  const view = new ArkMainView({ app: { workspace: { on: vi.fn(), offref: vi.fn(), getActiveFile: () => null }, vault: { on: vi.fn(), getName: () => 'test' } } } as never, {
    settings: DEFAULT_SETTINGS, pluginViews: views, mcp: vi.fn(), rememberSession: vi.fn(),
    // refreshStatus reads the vault path from the plugin while probing the server.
    app: { vault: { adapter: { basePath: 'test-vault' } } },
  } as never);
  document.body.append(view.containerEl);
  await view.onOpen();
  await vi.waitFor(() => expect(views.views.map(v => v.id)).toEqual(['plugin:tasks/board']));

  const content = () => view.containerEl.querySelector('.ark-content')!;
  // Base tabs (chat is open first) keep the clipping flex column the chat scroll design needs.
  // (jsdom cascades longhands but not the `overflow` shorthand, so the base overflow-y:hidden
  // contract is pinned by class absence plus the shipped rule, not by computed style here.)
  expect(dom.window.getComputedStyle(content()).display).toBe('flex');
  expect(content().classList.contains('ark-content-scroll')).toBe(false);

  view.switchTab('plugin:tasks/board');
  expect(content().classList.contains('ark-content-scroll')).toBe(true);
  expect(dom.window.getComputedStyle(content()).overflowY).toBe('auto');
  expect(dom.window.getComputedStyle(content()).display).toBe('block');

  for (const tab of ['chat', 'history', 'memory', 'settings', 'annotations']) {
    view.switchTab(tab);
    expect(content().classList.contains('ark-content-scroll')).toBe(false);
    expect(dom.window.getComputedStyle(content()).display).toBe('flex');
  }
  await view.onClose();
  views.dispose();
});

it('offers a 批注 tab that loads the active note’s annotations', async () => {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    calls.push(String(input));
    return new Response(JSON.stringify({
      note_path: '笔记/长文.md',
      content_hash: 'abc',
      annotations: [{
        id: 'a-1', note_path: '笔记/长文.md', scope: 'page', tag: 'idea', status: 'open',
        anchor: null, comment: '整页想法。', created_at: 'c', updated_at: 'u', line_range: null,
      }],
      open_counts: { '笔记/长文.md': 1 },
    }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
  const workspace = {
    on: vi.fn(), offref: vi.fn(),
    getActiveFile: () => ({ path: '笔记/长文.md' }),
  };
  const view = new ArkMainView({ app: { workspace, vault: { on: vi.fn(), getName: () => 'test' } } } as never, {
    settings: { ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok' },
    pluginViews: new PluginViews(() => DEFAULT_SETTINGS, vi.fn(), async () => new Response('', { status: 503 })),
    mcp: vi.fn(), rememberSession: vi.fn(),
  } as never);
  document.body.append(view.containerEl);
  await view.onOpen();

  const tab = [...view.containerEl.querySelectorAll<HTMLButtonElement>('.ark-nav-btn')]
    .find((button) => button.textContent?.includes('批注'));
  expect(tab, 'the nav bar has no 批注 tab').toBeDefined();
  tab!.click();
  await vi.waitFor(() => expect(view.containerEl.querySelector('.ark-annotation-row')).not.toBeNull());

  const annotationCalls = calls.filter((url) => url.includes('/v1/annotations'));
  // One from the panel's own `onOpen`, one from the priming `onOpen` did before the tab was
  // ever clicked: the tally has to be known without visiting the tab.
  expect(annotationCalls.length).toBeGreaterThanOrEqual(1);
  expect(decodeURIComponent(annotationCalls[0])).toContain('path=笔记/长文.md');
  expect(view.containerEl.querySelector('.ark-annotation-comment')?.textContent).toBe('整页想法。');
  await view.onClose();
});

it('learns the open-remark count without the 批注 tab ever being opened', async () => {
  vi.stubGlobal('fetch', vi.fn(async () =>
    new Response(JSON.stringify({
      note_path: '笔记/长文.md',
      content_hash: 'abc',
      annotations: [],
      open_counts: { '笔记/长文.md': 4 },
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
  ));
  const workspace = {
    on: vi.fn(), offref: vi.fn(),
    getActiveFile: () => ({ path: '笔记/长文.md' }),
  };
  const counts = new AnnotationOpenCounts();
  const view = new ArkMainView({ app: { workspace, vault: { on: vi.fn(), getName: () => 'test' } } } as never, {
    settings: { ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok' },
    pluginViews: new PluginViews(() => DEFAULT_SETTINGS, vi.fn(), async () => new Response('', { status: 503 })),
    annotationCounts: counts,
    mcp: vi.fn(), rememberSession: vi.fn(),
  } as never);
  document.body.append(view.containerEl);
  await view.onOpen();

  // The 批注 tab was never selected: the chat request still reports this note's count, and the
  // badge agrees with it, because both read this one cache.
  await vi.waitFor(() => expect(counts.countFor('笔记/长文.md')).toBe(4));
  const badge = view.containerEl.querySelector('.ark-nav-badge');
  expect(badge?.textContent).toBe('4');
  await view.onClose();
});

it('routes a notified location to its view, mounting it before revealing and refusing an unknown id', async () => {
  // Ticket 07 put this branch in the shared shell, so it is pinned here rather than left to the
  // plugin view's own test: a reveal that ran before the mount would be lost (the mount is what
  // starts the view's load), and an id the catalog no longer holds must be reported, not obeyed.
  // The plugin module is imported from a data: URL, so it has no closure here: the observations
  // ride a global, the same way `pluginViews.test.ts` pins its reveal hook.
  const probe = { mounts: 0, seen: [] as Array<Record<string, string>>, order: [] as string[] };
  (globalThis as { __arkProbe?: typeof probe }).__arkProbe = probe;
  const views = new PluginViews(() => DEFAULT_SETTINGS, vi.fn(), async (url: string) => new Response(
    url.endsWith('/v1/plugins')
      ? JSON.stringify({ plugins: [
        { name: 'gardener', state: 'enabled', version: '0.1.0', error: null, view: '/v1/plugins/gardener/assets/view.js' },
      ] })
      : `export function setup(ctx) {
          ctx.registerView({id:'workbench',label:'知识园丁',icon:'sprout',
            mount(container) {
              globalThis.__arkProbe.mounts += 1;
              globalThis.__arkProbe.order.push('mount');
              container.textContent = 'mounted';
            },
            reveal(target) {
              globalThis.__arkProbe.seen.push(target);
              globalThis.__arkProbe.order.push('reveal:' + target.job);
            }});
        }`,
  ), source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  const view = new ArkMainView({ app: { workspace: { on: vi.fn(), offref: vi.fn(), getActiveFile: () => null }, vault: { on: vi.fn(), getName: () => 'test' } } } as never, {
    settings: DEFAULT_SETTINGS, pluginViews: views, mcp: vi.fn(), rememberSession: vi.fn(),
    app: { vault: { adapter: { basePath: 'test-vault' } } },
  } as never);
  document.body.append(view.containerEl);
  await view.onOpen();
  await vi.waitFor(() => expect(views.views.map(v => v.id)).toEqual(['plugin:gardener/workbench']));

  try {
    // The mounted-through path: the tab switch mounts the view, then the reveal positions it.
    // The order is the contract, not an incidental: a reveal before the mount would be lost.
    expect(view.revealPluginView('plugin:gardener/workbench', { job: 'job-1' })).toBe(true);
    expect(probe.mounts).toBe(1);
    expect(view.containerEl.querySelector('.ark-content')!.textContent).toBe('mounted');
    expect(probe.seen).toEqual([{ job: 'job-1' }]);
    expect(probe.order).toEqual(['mount', 'reveal:job-1']);

    // Revealing the tab already on screen must not remount it (a second mount would double-fetch).
    expect(view.revealPluginView('plugin:gardener/workbench', { job: 'job-2' })).toBe(true);
    expect(probe.mounts).toBe(1);
    expect(probe.seen).toEqual([{ job: 'job-1' }, { job: 'job-2' }]);

    // An id the catalog no longer holds (the plugin was disabled since): false, so main.ts says so.
    expect(view.revealPluginView('plugin:gardener/gone', { job: 'job-3' })).toBe(false);
    expect(view.containerEl.querySelector('.ark-content')!.textContent).toBe('mounted');
  } finally {
    delete (globalThis as { __arkProbe?: typeof probe }).__arkProbe;
  }

  await view.onClose();
  views.dispose();
});
