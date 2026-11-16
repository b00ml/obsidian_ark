import { JSDOM } from 'jsdom';
import { afterEach, expect, it, vi } from 'vitest';
import { PluginViews } from '../pluginViews';
import { renderPluginSettings } from '../panels/pluginSettingsPanel';
import { saveResult } from './fixtures/result';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
vi.stubGlobal('document', dom.window.document);
type Options = { cls?: string | string[]; text?: string; attr?: Record<string, string> };
Object.assign(dom.window.Element.prototype, {
  empty(this: Element) { this.replaceChildren(); },
  addClass(this: Element, ...names: string[]) { this.classList.add(...names); },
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

const SETTINGS = {
  settings: { label: 'hello', interval: 10, flag: false },
  declarations: [
    { key: 'label', type: 'string', default: 'hello', description: 'Greeting label.' },
    { key: 'interval', type: 'number', default: 10, description: 'Minutes between scans.' },
    { key: 'flag', type: 'boolean', default: false, description: 'Run loudly.' },
  ],
  note: null as string | null,
};

it('renders declared controls, saves changed values through the plugin API and shows refusals', async () => {
  const puts: Array<Record<string, unknown>> = [];
  let refuse = false;
  const fetcher = vi.fn(async (url: string, options?: RequestInit) => {
    expect(new Headers(options?.headers).get('Authorization')).toBe('Bearer secret');
    if (url.endsWith('/v1/plugins')) return new Response(JSON.stringify({ plugins: [
      { name: 'probe', state: 'enabled', version: '0.1.0', error: null, view: null, settings: true },
      { name: 'bare', state: 'enabled', version: '0.1.0', error: null, view: null, settings: false },
    ] }));
    if (url.endsWith('/probe/settings') && options?.method !== 'PUT') {
      return new Response(JSON.stringify(SETTINGS));
    }
    if (url.endsWith('/probe/settings')) {
      if (refuse) return new Response(JSON.stringify({ error: 'interval must be number' }), { status: 400 });
      const body = JSON.parse(String(options?.body)) as Record<string, unknown>;
      puts.push(body);
      return new Response(JSON.stringify({
        ...SETTINGS, settings: { ...SETTINGS.settings, ...body },
        note: 'Ark 工作区/probe/settings.md',
      }));
    }
    throw Error(url);
  });
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(), fetcher);
  await views.refresh();
  const container = dom.window.document.createElement('div');
  dom.window.document.body.append(container);
  await renderPluginSettings(container, views);

  const block = container.querySelector('[data-plugin="probe"]')!;
  expect(container.querySelector('[data-plugin="bare"]')).toBeNull();
  const inputs = [...block.querySelectorAll('input')] as HTMLInputElement[];
  expect(inputs.map(i => i.type)).toEqual(['text', 'number', 'checkbox']);
  expect(inputs.map(i => (i.type === 'checkbox' ? i.checked : i.value))).toEqual(['hello', '10', false]);
  expect(block.textContent).toContain('Minutes between scans.');
  expect(block.textContent).toContain('设置笔记尚未创建');
  const save = [...block.querySelectorAll('button')].find(b => b.textContent === '保存') as HTMLButtonElement;
  expect(save.disabled).toBe(true);

  // Only the changed value goes over the wire; the response resyncs the whole block.
  inputs[1].value = '7';
  inputs[1].dispatchEvent(new dom.window.Event('change'));
  expect(save.disabled).toBe(false);
  save.click();
  await vi.waitFor(() => expect(puts).toEqual([{ interval: 7 }]));
  await vi.waitFor(() => expect(block.textContent).toContain('Ark 工作区/probe/settings.md'));
  const resynced = [...block.querySelectorAll('input')] as HTMLInputElement[];
  expect(resynced[1].value).toBe('7');
  const saveAfter = [...block.querySelectorAll('button')].find(b => b.textContent === '保存') as HTMLButtonElement;
  expect(saveAfter.disabled).toBe(true);

  // A refused save shows the server's reason and keeps the edit; the retry goes through.
  refuse = true;
  resynced[1].value = '0';
  resynced[1].dispatchEvent(new dom.window.Event('change'));
  saveAfter.click();
  await vi.waitFor(() => expect(block.textContent).toContain('interval must be number'));
  expect(([...block.querySelectorAll('input')] as HTMLInputElement[])[1].value).toBe('0');
  refuse = false;
  saveAfter.click();
  await vi.waitFor(() => expect(puts).toEqual([{ interval: 7 }, { interval: 0 }]));
  expect(saveResult('plugin-settings-panel', {
    saved: puts, refused: 'interval must be number',
    bareHasNoBlock: container.querySelector('[data-plugin="bare"]') === null,
  })).toEqual({ saved: [{ interval: 7 }, { interval: 0 }], refused: 'interval must be number', bareHasNoBlock: true });
  views.dispose();
});

it('renders an empty section without declared settings and per-plugin load errors', async () => {
  const fetcher = vi.fn(async (url: string) => {
    if (url.endsWith('/v1/plugins')) return new Response(JSON.stringify({ plugins: [
      { name: 'broken', state: 'enabled', version: '0.1.0', error: null, view: null, settings: true },
    ] }));
    if (url.endsWith('/broken/settings')) {
      return new Response(JSON.stringify({ error: 'plugin route not found' }), { status: 404 });
    }
    throw Error(url);
  });
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(), fetcher);
  await views.refresh();
  const container = dom.window.document.createElement('div');
  dom.window.document.body.append(container);
  await renderPluginSettings(container, views);

  const block = container.querySelector('[data-plugin="broken"]')!;
  expect(block.textContent).toContain('plugin route not found');
  expect(block.querySelector('input')).toBeNull();

  const empty = dom.window.document.createElement('div');
  await renderPluginSettings(empty, new PluginViews(
    () => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(),
    async () => new Response(JSON.stringify({ plugins: [] }))));
  expect(empty.textContent).toContain('没有声明设置项');
  views.dispose();
});
