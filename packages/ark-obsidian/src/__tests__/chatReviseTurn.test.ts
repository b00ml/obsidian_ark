import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ArkMcpClient } from '../mcpClient';
import { ChatView } from '../chatView';
import { DEFAULT_SETTINGS } from '../settings';
import type { ReviseRequest } from '../annotationsView';

/**
 * The chat end of the revision loop (Spec 3b ticket 07): the bubble's two actions, and the one
 * signal that tells the shell the `批注` tab may be stale.
 *
 * Observed from outside: the DOM the panel draws, the MCP calls it makes, and whether the shell's
 * callback fired. The message stream is driven by a stubbed `fetch` that returns a real SSE body,
 * so the turn really runs through `processStream`.
 */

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

const NOTE = '笔记/长文.md';
const COMMIT = 'abcdef0123456789';

let container: HTMLElement;
let view: ChatView | null = null;
let stale: number;
let undoArgs: Record<string, unknown>[];

/** One SSE frame; the panel's parser reads `event:` and `data:` lines. */
function frame(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

/**
 * A streamed turn that ends with the given final snapshot.
 *
 * `commit: null` reproduces the server's answer for a turn that wrote nothing — the case the
 * bubble must not offer an undo for.
 */
function streamedTurn(commit: string | null, files = 1): string {
  const frames = [
    frame('ark.session', { session_id: 's-revise', turn_id: 'turn-1' }),
    frame('chat.completion.chunk', {
      id: 'c1', object: 'chat.completion.chunk', created: 0, model: 'fake',
      choices: [{ index: 0, delta: { role: 'assistant', content: '改好了。' }, finish_reason: null }],
    }),
    frame('ark.snapshot', {
      session_id: 's-revise', turn_id: 'turn-1', commit, files,
      totals: { input: 10, output: 5 },
    }),
    frame('chat.completion.chunk', {
      id: 'c1', object: 'chat.completion.chunk', created: 0, model: 'fake',
      choices: [{ index: 0, delta: {}, finish_reason: 'stop' }],
    }),
    'data: [DONE]\n\n',
  ];
  return frames.join('');
}

function makeView(client: Partial<ArkMcpClient> = {}): ChatView {
  const app = {
    workspace: {
      on: vi.fn(() => ({})),
      offref: vi.fn(),
      getActiveFile: () => ({ path: NOTE }),
      getActiveViewOfType: () => null,
    },
    vault: {
      on: vi.fn(() => ({})),
      getName: () => 'vault',
      getMarkdownFiles: () => [],
      getAbstractFileByPath: () => null,
    },
  };
  const chat = new ChatView(
    { app } as never,
    () => client as ArkMcpClient,
    () => ({ ...DEFAULT_SETTINGS, token: 'test-token' }),
    () => {},
    () => {},
    () => 0,
    () => { stale += 1; },
  );
  chat.host = container;
  return chat;
}

const REQUEST: ReviseRequest = {
  notePath: NOTE,
  annotations: [],
  prompt: `按批注改稿：\`${NOTE}\` 上还有 2 条未解决的批注。\n\n/revise ${NOTE}`,
  single: false,
};

beforeEach(() => {
  container = doc.createElement('div');
  doc.body.appendChild(container);
  stale = 0;
  undoArgs = [];
});

afterEach(async () => {
  if (view) await view.onClose();
  view = null;
  doc.body.replaceChildren();
  vi.restoreAllMocks();
});

function stubFetch(turn: string): void {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes('/v1/models')) {
      return new Response(JSON.stringify({ tiers: ['auto', 'chat'] }), {
        status: 200, headers: { 'Content-Type': 'application/json' },
      });
    }
    if (url.includes('/v1/chat/completions')) {
      return new Response(turn, {
        status: 200, headers: { 'Content-Type': 'text/event-stream' },
      });
    }
    return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } });
  }) as unknown as typeof fetch);
}

describe('a revision turn', () => {
  it('draws 查看双栏 Diff and 撤销本轮 under the reply that committed a snapshot', async () => {
    stubFetch(streamedTurn(COMMIT, 2));
    view = makeView();
    await view.onOpen();

    view.startReviseTurn(REQUEST);
    await flush();
    await flush();

    const diff = container.querySelector('.ark-turn-actions-diff') as HTMLButtonElement;
    const undo = container.querySelector('.ark-turn-actions-undo') as HTMLButtonElement;
    expect(diff?.textContent).toBe('查看双栏 Diff');
    expect(undo?.textContent).toBe('撤销本轮');
    expect(diff.getAttribute('type')).toBe('button');
    expect(undo.getAttribute('type')).toBe('button');
  });

  it('draws no footer for a turn that wrote nothing', async () => {
    stubFetch(streamedTurn(null, 0));
    view = makeView();
    await view.onOpen();

    view.startReviseTurn(REQUEST);
    await flush();
    await flush();

    expect(container.querySelector('.ark-turn-actions-diff')).toBeNull();
    expect(container.querySelector('.ark-turn-actions-undo')).toBeNull();
  });

  it('tells the shell the annotations are stale after a committed turn', async () => {
    stubFetch(streamedTurn(COMMIT, 1));
    view = makeView();
    await view.onOpen();

    view.startReviseTurn(REQUEST);
    await flush();
    await flush();

    expect(stale).toBeGreaterThan(0);
  });

  it('tells the shell after a revision turn that committed nothing', async () => {
    // Every remark may have been judged fine: no snapshot, but the panel's list is what said so.
    stubFetch(streamedTurn(null, 0));
    view = makeView();
    await view.onOpen();

    view.startReviseTurn(REQUEST);
    await flush();
    await flush();

    expect(stale).toBeGreaterThan(0);
  });

  it('does not touch the annotation list after an ordinary question', async () => {
    stubFetch(streamedTurn(null, 0));
    view = makeView();
    await view.onOpen();

    view.sendUserMessage('今天天气怎么样');
    await flush();
    await flush();

    expect(stale).toBe(0);
  });

  it('reverts the turn’s own commit and refreshes both surfaces afterwards', async () => {
    stubFetch(streamedTurn(COMMIT, 2));
    const client: Partial<ArkMcpClient> = {
      undo: vi.fn(async (args: Record<string, unknown>) => {
        undoArgs.push(args);
        return { isError: false, text: `undid ${COMMIT.slice(0, 8)} in newsha` };
      }),
      history: vi.fn(async () => ({ isError: false, text: '' })),
    } as unknown as Partial<ArkMcpClient>;
    view = makeView(client);
    await view.onOpen();

    view.startReviseTurn(REQUEST);
    await flush();
    await flush();
    const before = stale;

    (container.querySelector('.ark-turn-actions-undo') as HTMLButtonElement).click();
    await flush();
    await flush();

    // The undo names *this turn's* commit, not "the latest snapshot".
    expect(undoArgs).toEqual([{ commit: COMMIT }]);
    expect(stale).toBeGreaterThan(before);
  });

  it('refuses to start a revision while another turn is running', async () => {
    stubFetch(streamedTurn(COMMIT, 1));
    view = makeView();
    await view.onOpen();

    view.startReviseTurn(REQUEST);
    // Second call lands while the first is still streaming.
    view.startReviseTurn(REQUEST);
    await flush();
    await flush();

    const { Notice } = await import('./fixtures/obsidian');
    expect(Notice.shown.join(' ')).toContain('还在运行');
  });
});
