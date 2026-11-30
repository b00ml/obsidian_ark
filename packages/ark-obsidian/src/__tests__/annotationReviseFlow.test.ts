import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AnnotationsView, type ReviseRequest } from '../annotationsView';
import { AnnotationOpenCounts } from '../annotationsCache';
import type { AnnotationView } from '../../ark-ui/src/index';
import { DEFAULT_SETTINGS } from '../settings';
import { Notice } from './fixtures/obsidian';

/**
 * The two revise entry points as the shell runs them (Spec 3b ticket 07).
 *
 * Everything observed here is public: the request handed to the chat, the tab's DOM, and the HTTP
 * calls the tab makes. The chat's own turn machinery is covered in `reviseTurn.test.ts` and
 * `chatView.test.ts`; this file is about the panel end of the loop — which remarks it offers to
 * send, and what it does when there is nothing to send.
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

const NOTE = '笔记/长文.md';

const DELETE_REMARK = {
  id: 'a-20261130-aaa111',
  note_path: NOTE,
  scope: 'selection' as const,
  tag: 'delete' as const,
  status: 'open' as const,
  anchor: { exact: '需要删减的句子。', prefix: '', suffix: '', heading: '小节', line_hint: [7, 7] as [number, number], base_hash: 'abc' },
  comment: '这句是废话，删掉。',
  created_at: '2026-11-30T10:00:00+08:00',
  updated_at: '2026-11-30T10:00:00+08:00',
  line_range: [7, 7],
  drifted: false,
};

const VERIFY_REMARK = {
  ...DELETE_REMARK,
  id: 'a-20261130-bbb222',
  tag: 'verify' as const,
  comment: '这里的年份对不对？查一下。',
  anchor: { ...DELETE_REMARK.anchor, exact: '第一段，用来做引言。', heading: null, line_hint: [3, 3] as [number, number] },
  line_range: [3, 3],
};

const RESOLVED_REMARK = {
  ...DELETE_REMARK,
  id: 'a-20261130-ccc333',
  status: 'resolved' as const,
  comment: '已经改好了。',
};

const LIST_BODY = {
  note_path: NOTE,
  content_hash: 'deadbeef',
  annotations: [DELETE_REMARK, VERIFY_REMARK],
  open_counts: { [NOTE]: 2 },
};

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

let container: HTMLElement;
let requests: ReviseRequest[];
let counts: AnnotationOpenCounts;
let listBody: unknown;

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function makeView(): AnnotationsView {
  const view = new AnnotationsView(
    {
      workspace: {
        getActiveFile: () => ({ path: NOTE }),
        getActiveViewOfType: () => null,
      },
    } as never,
    () => ({ ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok' }),
    (_initial, done) => done(null),
    counts,
  );
  view.host = container;
  // The chat end of the loop: the shell hands this to `ChatView.startReviseTurn`.
  view.onRevise = (request) => requests.push(request);
  return view;
}

beforeEach(() => {
  container = doc.createElement('div');
  doc.body.appendChild(container);
  requests = [];
  Notice.shown.length = 0;
  counts = new AnnotationOpenCounts();
  listBody = LIST_BODY;
  globalThis.fetch = vi.fn(async () => jsonResponse(listBody)) as unknown as typeof fetch;
});

afterEach(() => {
  doc.body.replaceChildren();
  vi.restoreAllMocks();
});

describe('the two revise entry points', () => {
  it('offers 一键交给 Agent 改稿 only when the shell wired a chat', async () => {
    const view = makeView();
    await view.onOpen();
    expect(container.querySelector('.ark-annotation-revise-all')?.textContent).toBe(
      '一键交给 Agent 改稿',
    );

    const bare = new AnnotationsView(
      { workspace: { getActiveFile: () => ({ path: NOTE }), getActiveViewOfType: () => null } } as never,
      () => ({ ...DEFAULT_SETTINGS, serverUrl: 'http://127.0.0.1:8650', token: 'tok' }),
      (_initial, done) => done(null),
      counts,
    );
    const other = doc.createElement('div');
    doc.body.appendChild(other);
    bare.host = other;
    await bare.onOpen();

    expect(other.querySelector('.ark-annotation-revise-all')).toBeNull();
    expect(other.querySelector('.ark-annotation-revise')).toBeNull();
  });

  it('hands every open remark to one turn, and names the Skill and the note', async () => {
    const view = makeView();
    await view.onOpen();

    (container.querySelector('.ark-annotation-revise-all') as HTMLButtonElement).click();

    expect(requests).toHaveLength(1);
    const [request] = requests;
    expect(request.single).toBe(false);
    expect(request.notePath).toBe(NOTE);
    // The settled remark is not re-sent, and both open ones are.
    expect(request.annotations.map((a: AnnotationView) => a.id)).toEqual([
      DELETE_REMARK.id,
      VERIFY_REMARK.id,
    ]);
    // The message names the note and the Skill by path, which is what pre-mounts the toolset.
    expect(request.prompt).toContain(NOTE);
    expect(request.prompt).toContain('/revise');
    expect(request.prompt).toContain('2 条');
    expect(request.prompt).toContain('删减');
    expect(request.prompt).toContain('查证');
  });

  it('hands exactly one remark to a single-card turn', async () => {
    const view = makeView();
    await view.onOpen();

    const row = container.querySelector(`[data-annotation-id="${VERIFY_REMARK.id}"]`) as HTMLElement;
    (row.querySelector('.ark-annotation-revise') as HTMLButtonElement).click();

    expect(requests).toHaveLength(1);
    const [request] = requests;
    expect(request.single).toBe(true);
    expect(request.annotations.map((a: AnnotationView) => a.id)).toEqual([VERIFY_REMARK.id]);
    expect(request.prompt).toContain(NOTE);
    expect(request.prompt).toContain('/revise');
  });

  it('offers the single-card action only on an open remark', async () => {
    listBody = {
      ...LIST_BODY,
      annotations: [DELETE_REMARK, RESOLVED_REMARK],
      open_counts: { [NOTE]: 1 },
    };
    const view = makeView();
    await view.onOpen();
    await view.setStatusFilter('all');

    const settled = container.querySelector(
      `[data-annotation-id="${RESOLVED_REMARK.id}"]`,
    ) as HTMLElement;
    expect(settled).not.toBeNull();
    expect(settled.querySelector('.ark-annotation-revise')).toBeNull();
  });

  it('says why instead of dispatching when nothing is open', async () => {
    listBody = { ...LIST_BODY, annotations: [], open_counts: {} };
    const view = makeView();
    await view.onOpen();

    view.reviseAll();

    expect(requests).toHaveLength(0);
    expect(Notice.shown.join(' ')).toContain('没有未解决的批注');
  });

  it('does not offer a revision turn for a vault-wide list of another note', async () => {
    // `全部笔记` shows many paths; the request must still target the note the tab follows, so a
    // remark from another note can never ride the turn.
    listBody = {
      note_path: null,
      content_hash: null,
      annotations: [
        DELETE_REMARK,
        { ...VERIFY_REMARK, id: 'a-other', note_path: '笔记/别的.md' },
      ],
      open_counts: { [NOTE]: 1, '笔记/别的.md': 1 },
    };
    const view = makeView();
    await view.onOpen();
    await view.setScope('all');

    view.reviseAll();

    expect(requests).toHaveLength(1);
    expect(requests[0].annotations.map((a: AnnotationView) => a.id)).toEqual([DELETE_REMARK.id]);
    expect(requests[0].annotations.every((a: AnnotationView) => a.note_path === NOTE)).toBe(true);
  });
});
