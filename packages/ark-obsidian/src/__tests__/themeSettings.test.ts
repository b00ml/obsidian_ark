import { JSDOM } from 'jsdom';
import { afterEach, expect, it, vi } from 'vitest';
import ArkPlugin from '../main';
import { ArkMainView } from '../mainView';
import { renderSettingsPanel } from '../panels/settingsPanel';
import { PluginViews } from '../pluginViews';
import { DEFAULT_SETTINGS } from '../settings';
import { Setting } from './fixtures/obsidian';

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
afterEach(() => {
  dom.window.document.body.replaceChildren();
  settingRegistry.length = 0;
  vi.restoreAllMocks();
});

/* Purpose-built Setting double: instances register themselves and keep their components, so the
   test drives the dropdown / color picker / reset button exactly like a user would. */
interface StubComponent {
  options: Array<{ value: string; label: string }>;
  value: string;
  buttonText?: string;
  inputEl: HTMLInputElement;
  addOption(value: string, label: string): StubComponent;
  setValue(value: string): StubComponent;
  onChange(cb: (value: string) => unknown): void;
  onClick(cb: () => unknown): void;
  setButtonText(text: string): StubComponent;
  setCta(): StubComponent;
  setTooltip(): StubComponent;
  setPlaceholder(text: string): StubComponent;
  change(value: string): Promise<unknown>;
  click(): Promise<unknown>;
}

const settingRegistry: Array<{ name: string; components: StubComponent[] }> = [];

function stubComponent(): StubComponent {
  const changes: Array<(value: string) => unknown> = [];
  const clicks: Array<() => unknown> = [];
  const component: StubComponent = {
    options: [],
    value: '',
    inputEl: document.createElement('input'),
    addOption(value: string, label: string) { this.options.push({ value, label }); return this; },
    setValue(value: string) { this.value = value; return this; },
    onChange(cb: (value: string) => unknown) { changes.push(cb); },
    onClick(cb: () => unknown) { clicks.push(cb); },
    setButtonText(text: string) { this.buttonText = text; return this; },
    setCta() { return this; },
    setTooltip() { return this; },
    setPlaceholder() { return this; },
    change(value: string) { return Promise.all(changes.map((cb) => cb(value))); },
    click() { return Promise.all(clicks.map((cb) => cb())); },
  };
  return component;
}

Object.assign(Setting.prototype, {
  setName(this: { name?: string; components?: StubComponent[] }, name: string) {
    this.name = name;
    const record = settingRegistry.find((entry) => entry.name === name);
    const entry = record ?? { name, components: [] };
    if (!record) settingRegistry.push(entry);
    this.components = entry.components;
    return this;
  },
  setDesc() { return this; },
  addDropdown(this: { name?: string; components?: StubComponent[] }, cb: (c: StubComponent) => void) {
    const c = stubComponent();
    (this.components ??= []).push(c);
    cb(c);
    return this;
  },
  addColorPicker(this: { name?: string; components?: StubComponent[] }, cb: (c: StubComponent) => void) {
    const c = stubComponent();
    (this.components ??= []).push(c);
    cb(c);
    return this;
  },
  addExtraButton(this: { name?: string; components?: StubComponent[] }, cb: (c: StubComponent) => void) {
    const c = stubComponent();
    (this.components ??= []).push(c);
    cb(c);
    return this;
  },
  addButton(this: { name?: string; components?: StubComponent[] }, cb: (c: StubComponent) => void) {
    const c = stubComponent();
    (this.components ??= []).push(c);
    cb(c);
    return this;
  },
  addText(this: { name?: string; components?: StubComponent[] }, cb: (c: StubComponent) => void) {
    const c = stubComponent();
    (this.components ??= []).push(c);
    cb(c);
    return this;
  },
});

const setting = (name: string) => settingRegistry.find((entry) => entry.name === name)!;

it('applies theme preset and accent changes immediately to the main view root and persists them', async () => {
  const leaves: Array<{ view: unknown }> = [];
  const workspace = { on: vi.fn(), offref: vi.fn(), getActiveFile: () => null, getLeavesOfType: vi.fn(() => leaves) };
  const app = { workspace, vault: { on: vi.fn(), getName: () => 'test', adapter: { basePath: 'test-vault' } } };
  const plugin = new ArkPlugin(app as never, {} as never);
  plugin.settings = { ...DEFAULT_SETTINGS, themePreset: 'neutral', accentColor: '#8b7cf6' };
  plugin.pluginViews = new PluginViews(() => plugin.settings, vi.fn(), async () => new Response('', { status: 503 }));
  const saves = vi.fn(async () => {});
  (plugin as { saveSettings: unknown }).saveSettings = saves;

  const mainView = new ArkMainView({ app } as never, plugin);
  leaves.push({ view: mainView });
  document.body.append(mainView.containerEl);
  await mainView.onOpen();

  // Opening with a saved preset + accent renders them onto the root container (persisted state).
  const root = mainView.containerEl.children[1] as HTMLElement;
  expect(root.getAttribute('data-ark-theme')).toBe('neutral');
  expect(root.style.getPropertyValue('--ark-accent')).toBe('#8b7cf6');

  const container = document.createElement('div');
  document.body.append(container);
  renderSettingsPanel(container, plugin);

  const presetDropdown = setting('主题预设').components.find((c) => c.options.some((o) => o.value === 'host'))!;
  expect(presetDropdown.options.map((o) => o.value)).toEqual(['host', 'neutral', 'paper', 'contrast']);
  expect(presetDropdown.value).toBe('neutral');

  await presetDropdown.change('paper');
  expect(plugin.settings.themePreset).toBe('paper');
  expect(saves).toHaveBeenCalled();
  expect(root.getAttribute('data-ark-theme')).toBe('paper');

  const accentSetting = setting('强调色');
  const picker = accentSetting.components[0];
  expect(picker.value).toBe('#8b7cf6');
  await picker.change('#ABC');
  expect(plugin.settings.accentColor).toBe('#aabbcc');
  expect(root.style.getPropertyValue('--ark-accent')).toBe('#aabbcc');

  const reset = accentSetting.components.find((c) => c.buttonText === '清除强调色')!;
  await reset.click();
  expect(plugin.settings.accentColor).toBe('');
  expect(root.style.getPropertyValue('--ark-accent')).toBe('');
  expect(root.getAttribute('data-ark-theme')).toBe('paper'); // preset survives the accent reset

  await presetDropdown.change('host');
  expect(root.getAttribute('data-ark-theme')).toBeNull();
  expect(root.style.length).toBe(0); // host writes nothing at all

  await mainView.onClose();
});

it('opening a view with default settings writes nothing onto the root container', async () => {
  const workspace = { on: vi.fn(), offref: vi.fn(), getActiveFile: () => null, getLeavesOfType: () => [] };
  const app = { workspace, vault: { on: vi.fn(), getName: () => 'test' } };
  const plugin = new ArkPlugin(app as never, {} as never);
  plugin.settings = { ...DEFAULT_SETTINGS };
  plugin.pluginViews = new PluginViews(() => plugin.settings, vi.fn(), async () => new Response('', { status: 503 }));

  const mainView = new ArkMainView({ app } as never, plugin);
  document.body.append(mainView.containerEl);
  await mainView.onOpen();

  const root = mainView.containerEl.children[1] as HTMLElement;
  expect(root.hasAttribute('data-ark-theme')).toBe(false);
  expect(root.style.length).toBe(0);
  await mainView.onClose();
});
