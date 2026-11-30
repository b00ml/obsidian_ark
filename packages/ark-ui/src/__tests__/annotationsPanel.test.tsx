/**
 * AnnotationsPanel — the `批注` tab's list, rendered from plain data.
 *
 * External behavior only: what the DOM shows and which callback a click reaches. The panel
 * knows nothing about Obsidian or HTTP — a host hands it the annotations it fetched and
 * receives the intent back as a callback (DESIGN.md §5: the shared primitive layer owns the
 * view, the shell owns the transport).
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'preact';
import { AnnotationsPanel, locateTargetOf, type AnnotationView } from '../annotations/AnnotationsPanel';

const SELECTION: AnnotationView = {
  id: 'a-20261130-aaa111',
  note_path: '笔记/长文.md',
  scope: 'selection',
  tag: 'delete',
  status: 'open',
  anchor: {
    exact: '需要删减的句子。',
    prefix: '',
    suffix: '',
    heading: '小节',
    line_hint: [7, 7],
    base_hash: 'abc',
  },
  comment: '这句是废话，删掉。',
  created_at: '2026-11-30T10:00:00+08:00',
  updated_at: '2026-11-30T10:00:00+08:00',
  line_range: [7, 7],
  drifted: false,
};

const PAGE: AnnotationView = {
  ...SELECTION,
  id: 'a-20261130-bbb222',
  scope: 'page',
  tag: 'idea',
  anchor: null,
  comment: '整篇需要换一个叙述视角。',
  line_range: null,
  drifted: false,
};

function noop(): void {}

function mount(props: Partial<Parameters<typeof AnnotationsPanel>[0]> = {}): {
  container: HTMLElement;
  handlers: Record<'onAddPage' | 'onLocate' | 'onToggleStatus' | 'onDelete', ReturnType<typeof vi.fn>>;
} {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const handlers = {
    onAddPage: vi.fn(),
    onLocate: vi.fn(),
    onToggleStatus: vi.fn(),
    onDelete: vi.fn(),
  };
  render(
    <AnnotationsPanel
      annotations={[SELECTION]}
      activeNotePath="笔记/长文.md"
      onAddPage={handlers.onAddPage}
      onLocate={handlers.onLocate}
      onToggleStatus={handlers.onToggleStatus}
      onDelete={handlers.onDelete}
      onEmptyAction={noop}
      {...props}
    />,
    container,
  );
  return { container, handlers };
}

beforeEach(() => {
  document.body.replaceChildren();
});

describe('AnnotationsPanel', () => {
  it('renders one item per annotation with its intent badge, section and quoted passage', () => {
    const { container } = mount({ annotations: [SELECTION, PAGE] });

    const rows = [...container.querySelectorAll('.ark-annotation-row')];
    expect(rows).toHaveLength(2);
    expect(rows[0].querySelector('.ark-badge')?.textContent).toBe('删减');
    expect(rows[0].querySelector('.ark-annotation-heading')?.textContent).toBe('小节');
    expect(rows[0].querySelector('.ark-annotation-quote')?.textContent).toContain('需要删减的句子。');
    expect(rows[0].querySelector('.ark-annotation-comment')?.textContent).toBe('这句是废话，删掉。');
    // A page annotation has no passage to quote and no section to name.
    expect(rows[1].querySelector('.ark-annotation-quote')).toBeNull();
    expect(rows[1].querySelector('.ark-annotation-heading')).toBeNull();
  });

  it('offers the top-bar `+ 整页` action and reports it', () => {
    const { container, handlers } = mount();
    const add = container.querySelector('.ark-annotation-add') as HTMLButtonElement;

    expect(add.textContent).toBe('+ 整页');
    add.click();

    expect(handlers.onAddPage).toHaveBeenCalledTimes(1);
  });

  it('shows an empty state with a way out when the note has no annotations', () => {
    const onEmptyAction = vi.fn();
    const { container } = mount({ annotations: [], onEmptyAction });

    expect(container.textContent).toContain('还没有批注');
    const action = container.querySelector('.ark-empty-action') as HTMLButtonElement;
    expect(action.textContent).toBeTruthy();
    action.click();

    expect(onEmptyAction).toHaveBeenCalledTimes(1);
  });

  it('reveals each secondary action only on hover or focus (they are still real buttons)', () => {
    const { container } = mount();
    const actions = container.querySelector('.ark-annotation-actions') as HTMLElement;

    expect(actions).not.toBeNull();
    // Every secondary control is a native button: keyboard reachable, activatable, labelled.
    const buttons = [...actions.querySelectorAll('button')];
    expect(buttons.length).toBeGreaterThanOrEqual(3);
    for (const button of buttons) {
      expect(button.getAttribute('type')).toBe('button');
      expect(button.textContent?.trim()).toBeTruthy();
    }
  });

  it('reports locate, resolve and delete with the annotation they belong to', () => {
    const { container, handlers } = mount();

    (container.querySelector('.ark-annotation-locate') as HTMLButtonElement).click();
    (container.querySelector('.ark-annotation-status') as HTMLButtonElement).click();
    (container.querySelector('.ark-annotation-delete') as HTMLButtonElement).click();

    expect(handlers.onLocate).toHaveBeenCalledWith(SELECTION);
    expect(handlers.onToggleStatus).toHaveBeenCalledWith(SELECTION);
    expect(handlers.onDelete).toHaveBeenCalledWith(SELECTION);
  });

  it('shows a resolved item as settled and offers to reopen it', () => {
    const resolved: AnnotationView = { ...SELECTION, status: 'resolved' };
    const { container } = mount({ annotations: [resolved] });

    expect(container.querySelector('.ark-annotation-row')?.getAttribute('data-status')).toBe('resolved');
    expect((container.querySelector('.ark-annotation-status') as HTMLButtonElement).textContent).toBe('重新打开');
  });

  it('marks a drifted annotation so the user is not sent to the wrong paragraph', () => {
    const drifted: AnnotationView = { ...SELECTION, line_range: [5, 5], drifted: true };
    const { container } = mount({ annotations: [drifted] });

    expect(container.querySelector('.ark-annotation-drift')?.textContent).toContain('原文已变动');
  });

  it('sends 定位 to the section for a drifted remark and to the passage for a live one', () => {
    // The two cases are told apart by the button itself, so a host never has to re-derive the
    // rule from `drifted` — and the tooltip says which of the two it is about to do.
    const live = mount({ annotations: [SELECTION] });
    const liveButton = live.container.querySelector('.ark-annotation-locate') as HTMLButtonElement;
    expect(liveButton.getAttribute('data-locate-kind')).toBe('passage');
    expect(liveButton.title).toBe('跳到原文');

    document.body.replaceChildren();
    const drifted = mount({ annotations: [{ ...SELECTION, line_range: [5, 5], drifted: true }] });
    const driftedButton = drifted.container.querySelector('.ark-annotation-locate') as HTMLButtonElement;
    expect(driftedButton.getAttribute('data-locate-kind')).toBe('section');
    expect(driftedButton.title).toContain('小节');
    expect(driftedButton.title).toContain('原文已变动');
  });

  it('locates a page remark nowhere, because it points at no passage', () => {
    const { container } = mount({ annotations: [PAGE] });

    const button = container.querySelector('.ark-annotation-locate') as HTMLButtonElement;
    expect(button.getAttribute('data-locate-kind')).toBe('none');
    expect(button.title).toContain('没有可定位的位置');
  });

  it('reports the exact range a host should select, or none at all', () => {
    expect(locateTargetOf(SELECTION)).toEqual({ start: 7, end: 7, kind: 'passage' });
    expect(locateTargetOf({ ...SELECTION, line_range: [5, 5], drifted: true })).toEqual({
      start: 5,
      end: 5,
      kind: 'section',
    });
    // A remark the server could not place, or a range that is not a range, gets no target:
    // an invalid line would make the host scroll somewhere arbitrary.
    expect(locateTargetOf(PAGE)).toBeNull();
    expect(locateTargetOf({ ...SELECTION, line_range: null })).toBeNull();
    expect(locateTargetOf({ ...SELECTION, line_range: [0, 3] })).toBeNull();
    expect(locateTargetOf({ ...SELECTION, line_range: [5, 2] })).toBeNull();
  });

  it('renders the Agent note when a revision left one, and nothing when it did not', () => {
    const withNote: AnnotationView = { ...SELECTION, agent_note: '查证后与原句不符，待确认。' };
    const first = mount({ annotations: [withNote] });
    expect(first.container.querySelector('.ark-annotation-agent-note')?.textContent).toContain(
      '查证后与原句不符，待确认。',
    );

    document.body.replaceChildren();
    const second = mount({ annotations: [SELECTION] });
    expect(second.container.querySelector('.ark-annotation-agent-note')).toBeNull();
  });

  it('keeps every item flat: no card nested inside another bordered panel', () => {
    const { container } = mount({ annotations: [SELECTION, PAGE] });

    for (const row of [...container.querySelectorAll('.ark-annotation-row')]) {
      expect(row.querySelector('.ark-annotation-row')).toBeNull();
      expect(row.parentElement?.className).not.toContain('ark-annotation-row');
    }
  });

  it('renders the note path on a vault-wide list and omits it for the current note', () => {
    const first = mount({ annotations: [{ ...SELECTION, note_path: '笔记/另一篇.md' }], scope: 'all' });
    expect(first.container.querySelector('.ark-annotation-path')?.textContent).toBe('笔记/另一篇.md');

    document.body.replaceChildren();
    const second = mount({ annotations: [SELECTION], scope: 'page' });
    expect(second.container.querySelector('.ark-annotation-path')).toBeNull();
  });
});
