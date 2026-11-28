import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ArkMcpClient } from '../mcpClient';
import { ChatView } from '../chatView';
import { DEFAULT_SETTINGS, type ArkSettings } from '../settings';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;
vi.stubGlobal('document', doc);
vi.stubGlobal('window', dom.window);

type Options = { cls?: string | string[]; text?: string; attr?: Record<string, string> };
Object.assign(dom.window.Element.prototype, {
  empty(this: Element) { this.replaceChildren(); },
  addClass(this: Element, ...names: string[]) { this.classList.add(...names); },
  toggleClass(this: Element, name: string, enabled: boolean) { this.classList.toggle(name, enabled); },
  setText(this: Element, text: string) { this.textContent = text; },
  createEl(this: Element, tag: string, options: Options = {}) {
    const el = doc.createElement(tag);
    if (options.cls) el.className = [options.cls].flat().join(' ');
    if (options.text) el.textContent = options.text;
    for (const [key, value] of Object.entries(options.attr ?? {})) el.setAttribute(key, value);
    this.append(el);
    return el;
  },
  createDiv(this: Element, options?: Options) { return this.createEl('div', options); },
  createSpan(this: Element, options?: Options) { return this.createEl('span', options); },
});

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

/** Open the drawer the way the user does: through the toolbar's session button. */
async function openDrawer(): Promise<void> {
  (container.querySelector('.ark-session-btn') as HTMLButtonElement).click();
  await flush();
}

/** Route the connection probe and the session list; everything else fails loudly. */
function stubFetch(sessions: unknown[]): void {
  const respond = (url: string): { ok: boolean; status: number; json: () => Promise<unknown>; text: () => Promise<string> } => {
    if (url.includes('/v1/models')) {
      return { ok: true, status: 200, json: async () => ({ tiers: ['auto', 'chat'] }), text: async () => '' };
    }
    if (url.includes('/v1/sessions')) {
      return { ok: true, status: 200, json: async () => ({ data: sessions }), text: async () => '' };
    }
    return { ok: false, status: 404, json: async () => ({}), text: async () => 'not found' };
  };
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => Promise.resolve(respond(String(input)))));
}

let container: HTMLElement;
let view: ChatView;

function makeView(settings: Partial<ArkSettings> = {}): ChatView {
  const app = {
    workspace: {
      on: vi.fn(() => ({})),
      offref: vi.fn(),
      getActiveFile: () => undefined,
      getActiveViewOfType: () => null,
    },
    vault: {
      on: vi.fn(() => ({})),
      getName: () => 'vault',
      getMarkdownFiles: () => [],
      getAbstractFileByPath: () => null,
    },
  };
  const client = {} as ArkMcpClient;
  const chatView = new ChatView(
    { app } as never,
    () => client,
    () => ({ ...DEFAULT_SETTINGS, token: 'test-token', ...settings }),
    () => {},
    () => {},
  );
  chatView.host = container;
  return chatView;
}

beforeEach(() => {
  container = doc.createElement('div');
  doc.body.appendChild(container);
});

afterEach(async () => {
  if (view) await view.onClose();
  doc.body.replaceChildren();
  vi.restoreAllMocks();
});

describe('the sessions drawer', () => {
  it('shows the shared empty state with its 新建对话 way out when no session exists', async () => {
    stubFetch([]);
    view = makeView();
    await view.onOpen();
    await openDrawer();
    await flush();

    expect(container.textContent).toContain('还没有会话');
    const action = container.querySelector('.ark-empty-action') as HTMLButtonElement;
    expect(action.textContent).toBe('新建对话');

    // The way out starts a new conversation and closes the drawer.
    action.click();
    await flush();
    expect(container.querySelector('.ark-sessions-open')).toBeNull();
    expect(container.textContent).not.toContain('还没有会话');
  });

  it('marks the conversation that was open last time with the shared badge', async () => {
    stubFetch([{ session_id: 's-old', title: '昨天的会话', updated_at: '2026-01-01T00:00:00Z', turns: 2, tokens: 100 }]);
    view = makeView({ lastSessionId: 's-old' });
    await view.onOpen();
    await openDrawer();
    await flush();

    const badge = container.querySelector('.ark-session-row-last .ark-badge');
    expect(badge?.textContent).toBe('上次');
  });
});
