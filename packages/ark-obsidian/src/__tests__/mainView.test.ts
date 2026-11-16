import { JSDOM } from 'jsdom';
import { afterEach, expect, it, vi } from 'vitest';
import { ArkMainView } from '../mainView';
import { PluginViews } from '../pluginViews';
import { DEFAULT_SETTINGS } from '../settings';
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
  })).toEqual({ sameTextarea: true, draft: 'Unsaved thought', timers: 1, workspaceListeners: 2, vaultListeners: 1 });
  await view.onClose();
  views.dispose();
});
