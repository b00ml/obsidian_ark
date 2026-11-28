import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ArkMcpClient } from '../mcpClient';
import { MemoryView } from '../memoryView';
import { DEFAULT_SETTINGS } from '../settings';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;
vi.stubGlobal('document', doc);
vi.stubGlobal('window', dom.window);

/* The view drives Obsidian's DOM helpers; jsdom gets the same tiny polyfill the other shell
   tests use. Empty states and status badges mount through the shared ark-ui primitives. */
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

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

// One entry file of Core's `search_memory` result: frontmatter fields + body.
const CONFIRMED_ENTRY = {
  id: 'mem-01',
  confirmed_via: 'user',
  content: '---\nkind: preference\nstatus: confirmed\nupdated: 2026-01-01\nquote: \nsource: 对话\n---\n回答保持简短。',
};
const INFERRED_ENTRY = {
  id: 'mem-02',
  content: '---\nkind: fact\nstatus: inferred\nupdated: 2026-01-02\nquote: \nsource: 对话\n---\n用户在写一部小说。',
};

let container: HTMLElement;
let searchMemory: ReturnType<typeof vi.fn>;

beforeEach(() => {
  container = doc.createElement('div');
  doc.body.appendChild(container);
  searchMemory = vi.fn();
});

afterEach(() => {
  doc.body.replaceChildren();
  vi.restoreAllMocks();
});

function makeView(): MemoryView {
  const client = { searchMemory } as unknown as ArkMcpClient;
  const view = new MemoryView({ app: {} } as never, () => client, () => ({ ...DEFAULT_SETTINGS, token: 'test-token' }));
  view.host = container;
  return view;
}

describe('MemoryView empty state', () => {
  it('shows the shared empty state with its way out, and refreshes when told to', async () => {
    searchMemory.mockResolvedValueOnce({ isError: false, text: '' });
    const view = makeView();
    await view.onOpen();

    expect(container.textContent).toContain('还没有记忆');
    const action = container.querySelector('.ark-empty-action') as HTMLButtonElement;
    expect(action.textContent).toBe('刷新');
    expect(searchMemory).toHaveBeenCalledTimes(1);

    action.click();
    await flush();
    expect(searchMemory).toHaveBeenCalledTimes(2);
  });

  it('offers 清除筛选 when a filter hides every entry, and the way out restores the list', async () => {
    searchMemory.mockResolvedValue({
      isError: false,
      text: JSON.stringify([CONFIRMED_ENTRY]),
    });
    const view = makeView();
    await view.onOpen();

    // Every entry is confirmed; asking for inferred ones empties the list.
    const chips = [...container.querySelectorAll('.ark-filter-chip')];
    const inferred = chips.find((c) => c.textContent?.includes('推断')) as HTMLButtonElement;
    inferred.click();
    await flush();
    expect(container.textContent).toContain('没有匹配的记忆');

    (container.querySelector('.ark-empty-action') as HTMLButtonElement).click();
    await flush();
    expect(container.textContent).toContain('回答保持简短。');
  });
});

describe('MemoryView status badge', () => {
  it('renders each entry status as the shared low-saturation badge, id kept on hover', async () => {
    searchMemory.mockResolvedValue({
      isError: false,
      text: JSON.stringify([CONFIRMED_ENTRY, INFERRED_ENTRY]),
    });
    const view = makeView();
    await view.onOpen();

    const badges = [...container.querySelectorAll('.ark-badge')];
    expect(badges.map((b) => b.textContent)).toEqual(['已确认', '推断']);
    expect(badges[0].className).toContain('ark-badge-success');
    expect(badges[1].className).toContain('ark-badge-warning');
    // The id is what `ark trace` takes, so it stays on hover rather than in the copy.
    expect(badges[0].getAttribute('title')).toBe('mem-01');
  });
});
