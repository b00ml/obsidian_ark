import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ChatView } from '../chatView';
import type { ArkMcpClient } from '../mcpClient';
import { DEFAULT_SETTINGS, type ArkSettings } from '../settings';

/**
 * The workbench focus as one real send builds it: which note, which visible range, which
 * selection — and how many review remarks are still open on that note.
 *
 * The value under test is a cross-layer fact: the agent admits `open_annotations_count`
 * (`ark_agent.projection.sanitize_workbench`), renders it as `- 未解决批注：N 条`, and uses it to
 * pre-mount its private `annotations` toolset. So the assertions here are about the request body
 * the composer actually posts, not about an internal accessor.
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

interface Sent {
  ark?: {
    workbench?: {
      active_note?: { path?: string; visible_range?: number[]; selection?: string; open_annotations_count?: number };
      attachments?: Array<Record<string, unknown>>;
    };
  };
}

let sent: Sent[];
let container: HTMLElement;
let activePath: string | null;
let openCount: number | undefined;

/** An SSE stream with one text delta and a terminal snapshot: enough to settle a turn. */
function sseBody(): ReadableStream<Uint8Array> {
  const text = [
    'event: ark.session',
    'data: {"session_id":"s-1","thread":null,"turn_id":"t-1"}',
    '',
    'data: {"choices":[{"delta":{"content":"好"}}]}',
    '',
    'event: ark.snapshot',
    'data: {"session_id":"s-1","turn_id":"t-1","totals":{"input":1,"output":1},"commit":null,"files":0}',
    '',
  ].join('\n');
  return new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(text));
      controller.close();
    },
  });
}

function makeView(options: { withCounts?: boolean } = {}): ChatView {
  const app = {
    workspace: {
      on: vi.fn(() => ({})),
      offref: vi.fn(),
      getActiveFile: () => (activePath === null ? undefined : { path: activePath }),
      getActiveViewOfType: () =>
        activePath === null
          ? null
          : {
              editor: {
                getVisibleRange: () => ({ from: { line: 3, ch: 0 }, to: { line: 9, ch: 0 } }),
                getSelection: () => '选中的一句',
              },
            },
    },
    vault: { on: vi.fn(), getName: () => 'vault', getMarkdownFiles: () => [] },
  };
  const client = {} as ArkMcpClient;
  const view = new ChatView(
    { app } as never,
    () => client,
    (): ArkSettings => ({ ...DEFAULT_SETTINGS, token: 'tok', serverUrl: 'http://127.0.0.1:8650' }),
    () => {},
    () => {},
    // The plugin's live tally, read at send time. `undefined` models a chat with no cache.
    options.withCounts === false ? undefined : () => openCount ?? 0,
  );
  view.host = container;
  return view;
}

beforeEach(() => {
  container = doc.createElement('div');
  doc.body.appendChild(container);
  sent = [];
  activePath = '笔记/长文.md';
  openCount = 3;
  globalThis.fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    const href = String(url);
    if (href.includes('/v1/chat/completions')) {
      sent.push(JSON.parse(String(init?.body ?? '{}')) as Sent);
      return new Response(sseBody(), { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
    }
    return new Response(JSON.stringify({ tiers: ['auto', 'chat'] }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as unknown as typeof fetch;
});

afterEach(() => {
  doc.body.replaceChildren();
  vi.restoreAllMocks();
});

/** Type into the composer and press send, as the user does. */
async function send(_view: ChatView, text = '你好'): Promise<void> {
  const textarea = container.querySelector('textarea') as HTMLTextAreaElement;
  textarea.value = text;
  textarea.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  (container.querySelector('.ark-send-btn') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(sent.length).toBeGreaterThan(0));
  await flush();
}

describe('the workbench focus on a real send', () => {
  it('carries the note, its visible range, its selection and the open remark count', async () => {
    const view = makeView();
    await view.onOpen();
    await send(view);

    expect(sent[0].ark?.workbench?.active_note).toEqual({
      path: '笔记/长文.md',
      visible_range: [3, 9],
      selection: '选中的一句',
      open_annotations_count: 3,
    });
  });

  it('sends the count the cache holds for the note in front, whatever it is', async () => {
    const view = makeView();
    await view.onOpen();

    openCount = 0;
    await send(view, '第一条');
    expect(sent[0].ark?.workbench?.active_note?.open_annotations_count).toBe(0);

    openCount = 7;
    await send(view, '第二条');
    // Burn-after-send: the second request carries this turn's count, not the first's.
    expect(sent[1].ark?.workbench?.active_note?.open_annotations_count).toBe(7);
  });

  it('carries no count at all when the chat has no annotation cache', async () => {
    const view = makeView({ withCounts: false });
    await view.onOpen();
    await send(view);

    const note = sent[0].ark?.workbench?.active_note;
    expect(note?.path).toBe('笔记/长文.md');
    // Absent, not 0: `- 未解决批注：0 条` would claim the review is finished.
    expect('open_annotations_count' in (note ?? {})).toBe(false);
  });

  it('drops the count with the rest of the focus when no note is open', async () => {
    const view = makeView();
    await view.onOpen();
    activePath = null;
    await send(view);

    expect(sent[0].ark?.workbench).toBeUndefined();
  });
});

describe('a selection attachment added to the composer', () => {
  it('survives a full panel re-render, and rides the very next request', async () => {
    const view = makeView();
    await view.onOpen();

    view.attachToChat({
      kind: 'selection',
      path: '笔记/长文.md',
      title: '第一章',
      snippet: '需要删减的句子',
    });
    expect(container.querySelectorAll('.ark-attachment-chip')).toHaveLength(1);

    // The panel rebuilds its whole root for structural changes and on every reopen. The chip is
    // instance state inside `ChatView`, not a node the plugin view owns, so it must come back —
    // a ticket-02-style remount that dropped it would lose a passage the writer just picked.
    await view.onOpen();
    expect(container.querySelectorAll('.ark-attachment-chip')).toHaveLength(1);
    expect(container.querySelector('.ark-attachment-title')?.textContent).toBe('第一章');

    await send(view);
    expect(sent[0].ark?.workbench?.attachments).toEqual([
      { kind: 'selection', path: '笔记/长文.md', title: '第一章', snippet: '需要删减的句子' },
    ]);
    // Burn-after-send: the chip is gone from the next composer, not from the next request only.
    expect(container.querySelectorAll('.ark-attachment-chip')).toHaveLength(0);
  });

  it('lets the writer remove a chip before sending, and then it never rides a request', async () => {
    const view = makeView();
    await view.onOpen();
    view.attachToChat({ kind: 'selection', path: '笔记/长文.md', title: '第一章', snippet: '句' });

    (container.querySelector('.ark-attachment-remove') as HTMLButtonElement).click();
    expect(container.querySelectorAll('.ark-attachment-chip')).toHaveLength(0);

    await send(view);
    expect(sent[0].ark?.workbench?.attachments).toBeUndefined();
  });
});
