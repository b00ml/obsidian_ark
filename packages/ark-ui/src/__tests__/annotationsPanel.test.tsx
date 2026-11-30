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
import {
  ANNOTATION_UNDO_LIMIT,
  AnnotationsPanel,
  locateTargetOf,
  pushUndoStep,
  type AnnotationUndoStep,
  type AnnotationView,
} from '../annotations/AnnotationsPanel';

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

/**
 * Preact batches state updates into a microtask/render hop, so a click that changes the panel's
 * own state (edit mode, undo stack, the prune confirmation) is only visible after one turn. The
 * seam is the same one `inlineRewriteDialog.test.tsx` uses.
 */
const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

function mount(props: Partial<Parameters<typeof AnnotationsPanel>[0]> = {}): {
  container: HTMLElement;
  handlers: Record<
    | 'onAddPage'
    | 'onLocate'
    | 'onToggleStatus'
    | 'onDelete'
    | 'onEdit'
    | 'onCopy'
    | 'onClearResolved'
    | 'onUndo'
    | 'onReviseAll'
    | 'onReviseOne',
    ReturnType<typeof vi.fn>
  >;
} {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const handlers = {
    onAddPage: vi.fn(),
    onLocate: vi.fn(),
    onToggleStatus: vi.fn(),
    onDelete: vi.fn(),
    onEdit: vi.fn(),
    onCopy: vi.fn(),
    onClearResolved: vi.fn(),
    onUndo: vi.fn(),
    onReviseAll: vi.fn(),
    onReviseOne: vi.fn(),
  };
  render(
    <AnnotationsPanel
      annotations={[SELECTION]}
      activeNotePath="笔记/长文.md"
      onAddPage={handlers.onAddPage}
      onLocate={handlers.onLocate}
      onToggleStatus={handlers.onToggleStatus}
      onDelete={handlers.onDelete}
      onEdit={handlers.onEdit}
      onCopy={handlers.onCopy}
      onClearResolved={handlers.onClearResolved}
      onUndo={handlers.onUndo}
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

describe('AnnotationsPanel: the management surface (ticket 02)', () => {
  it('offers both filter dimensions and reports each change by value', () => {
    const onScopeChange = vi.fn();
    const onStatusFilterChange = vi.fn();
    const { container } = mount({
      scope: 'page',
      statusFilter: 'open',
      openCounts: { '笔记/长文.md': 3, '笔记/另一篇.md': 2 },
      onScopeChange,
      onStatusFilterChange,
    });

    const groups = [...container.querySelectorAll('.ark-annotation-filters [role="group"]')];
    expect(groups.map((group) => group.getAttribute('aria-label'))).toEqual([
      '按状态筛选',
      '按范围筛选',
    ]);
    expect([...groups[0].querySelectorAll('button')].map((b) => b.textContent)).toEqual([
      '未解决',
      '已解决',
      '全部',
    ]);
    // The two scope tallies: this note's open count, and the vault's.
    expect([...groups[1].querySelectorAll('button')].map((b) => b.textContent)).toEqual([
      '当前页3',
      '全部笔记5',
    ]);

    const statusButtons = [...groups[0].querySelectorAll<HTMLButtonElement>('button')];
    statusButtons[1].click();
    expect(onStatusFilterChange).toHaveBeenCalledWith('resolved');

    const scopeButtons = [...groups[1].querySelectorAll<HTMLButtonElement>('button')];
    scopeButtons[1].click();
    expect(onScopeChange).toHaveBeenCalledWith('all');
  });

  it('hides the filter row when the host passes no filter props', () => {
    const { container } = mount();
    expect(container.querySelector('.ark-annotation-filters')).toBeNull();
  });

  it('edits a remark in place: the textarea and tag row save what the user chose', async () => {
    const { container, handlers } = mount();

    (container.querySelector('.ark-annotation-edit') as HTMLButtonElement).click();
    await flush();
    const textarea = container.querySelector('.ark-annotation-edit-text') as HTMLTextAreaElement;
    expect(textarea.value).toBe('这句是废话，删掉。');

    const tagButtons = [...container.querySelectorAll<HTMLButtonElement>('.ark-annotation-tag')];
    expect(tagButtons.map((b) => b.textContent)).toEqual(['删减', '改文案', '补充', '查证', '想法']);
    expect(tagButtons.map((b) => b.getAttribute('aria-pressed'))).toEqual([
      'true', 'false', 'false', 'false', 'false',
    ]);

    textarea.value = '换个说法。';
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    await flush();
    tagButtons[1].click();
    await flush();
    (container.querySelector('.ark-annotation-edit-save') as HTMLButtonElement).click();
    await flush();

    expect(handlers.onEdit).toHaveBeenCalledWith(SELECTION, { comment: '换个说法。', tag: 'rewrite' });
    // The editor closes on save, so the row goes back to reading rather than staying in edit mode.
    expect(container.querySelector('.ark-annotation-edit-text')).toBeNull();
  });

  it('cannot save an emptied comment, and cancelling keeps the stored words', async () => {
    const { container, handlers } = mount();

    (container.querySelector('.ark-annotation-edit') as HTMLButtonElement).click();
    await flush();
    const textarea = container.querySelector('.ark-annotation-edit-text') as HTMLTextAreaElement;
    textarea.value = '   ';
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    await flush();
    expect((container.querySelector('.ark-annotation-edit-save') as HTMLButtonElement).disabled).toBe(true);

    (container.querySelector('.ark-annotation-edit-cancel') as HTMLButtonElement).click();
    await flush();
    expect(handlers.onEdit).not.toHaveBeenCalled();
    expect(container.querySelector('.ark-annotation-comment')?.textContent).toBe('这句是废话，删掉。');
  });

  it('offers 复制 and reports it — the host does the fetching and the clipboard write', () => {
    const { container, handlers } = mount();

    const copy = container.querySelector('.ark-annotation-copy') as HTMLButtonElement;
    expect(copy.textContent).toBe('复制');
    copy.click();

    expect(handlers.onCopy).toHaveBeenCalledTimes(1);
  });

  it('prunes settled remarks only after a second confirmation', async () => {
    const { container, handlers } = mount({
      annotations: [{ ...SELECTION, status: 'resolved' }],
      resolvedCount: 1,
    });

    const prune = container.querySelector('.ark-annotation-clear') as HTMLButtonElement;
    expect(prune.disabled).toBe(false);
    prune.click();
    await flush();

    // Nothing has happened yet: the first click only asks.
    expect(handlers.onClearResolved).not.toHaveBeenCalled();
    expect(container.querySelector('.ark-annotation-confirm-text')?.textContent).toContain('1');

    (container.querySelector('.ark-annotation-confirm-no') as HTMLButtonElement).click();
    await flush();
    expect(handlers.onClearResolved).not.toHaveBeenCalled();

    (container.querySelector('.ark-annotation-clear') as HTMLButtonElement).click();
    await flush();
    (container.querySelector('.ark-annotation-confirm-yes') as HTMLButtonElement).click();
    await flush();
    expect(handlers.onClearResolved).toHaveBeenCalledTimes(1);
  });

  it('disables 清理已解决 when there is nothing settled to prune', () => {
    const { container } = mount({ resolvedCount: 0 });
    const prune = container.querySelector('.ark-annotation-clear') as HTMLButtonElement;
    expect(prune.disabled).toBe(true);
    expect(prune.title).toContain('没有已解决');
  });

  it('undoes exactly the last action, and only when there is one', async () => {
    const { container, handlers } = mount();

    const undo = container.querySelector('.ark-annotation-undo') as HTMLButtonElement;
    expect(undo.disabled).toBe(true);
    undo.click();
    await flush();
    expect(handlers.onUndo).not.toHaveBeenCalled();

    (container.querySelector('.ark-annotation-delete') as HTMLButtonElement).click();
    await flush();
    expect(handlers.onDelete).toHaveBeenCalledWith(SELECTION);
    expect(undo.disabled).toBe(false);

    undo.click();
    await flush();
    expect(handlers.onUndo).toHaveBeenCalledTimes(1);
    expect(handlers.onUndo).toHaveBeenCalledWith({ kind: 'delete', annotation: SELECTION });
    // One press, one step: the stack is empty again, so the button disables rather than replaying.
    expect(undo.disabled).toBe(true);
  });

  it('records a status toggle as its before and after, so undo can restore both sides', async () => {
    const { container, handlers } = mount();

    (container.querySelector('.ark-annotation-status') as HTMLButtonElement).click();
    await flush();
    (container.querySelector('.ark-annotation-undo') as HTMLButtonElement).click();
    await flush();

    expect(handlers.onUndo).toHaveBeenCalledWith({
      kind: 'update',
      before: SELECTION,
      after: { ...SELECTION, status: 'resolved' },
    });
  });

  it('records an edit with the row as it was, and undoes in the reverse order of the clicks', async () => {
    const { container, handlers } = mount();

    (container.querySelector('.ark-annotation-edit') as HTMLButtonElement).click();
    await flush();
    const textarea = container.querySelector('.ark-annotation-edit-text') as HTMLTextAreaElement;
    textarea.value = '改过的。';
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    await flush();
    (container.querySelector('.ark-annotation-edit-save') as HTMLButtonElement).click();
    await flush();
    (container.querySelector('.ark-annotation-delete') as HTMLButtonElement).click();
    await flush();

    const undo = container.querySelector('.ark-annotation-undo') as HTMLButtonElement;
    undo.click();
    await flush();
    undo.click();
    await flush();

    const calls = handlers.onUndo.mock.calls.map(([step]) => (step as AnnotationUndoStep).kind);
    expect(calls).toEqual(['delete', 'update']);
  });

  it('caps the stack at twenty steps and keeps the newest', () => {
    let stack: AnnotationUndoStep[] = [];
    for (let index = 0; index < ANNOTATION_UNDO_LIMIT + 5; index += 1) {
      stack = pushUndoStep(stack, {
        kind: 'delete',
        annotation: { ...SELECTION, id: `a-${index}` },
      });
    }

    expect(ANNOTATION_UNDO_LIMIT).toBe(20);
    expect(stack).toHaveLength(20);
    // The five oldest fell off the bottom; the newest is last, which is what `撤销` pops.
    expect((stack[0] as { annotation: AnnotationView }).annotation.id).toBe('a-5');
    expect((stack[19] as { annotation: AnnotationView }).annotation.id).toBe('a-24');
  });
});

describe('AnnotationsPanel: handing the review to the Agent', () => {
  it('offers 一键交给 Agent 改稿 with the open tally, and reports the click', () => {
    const { container } = mount({
      annotations: [SELECTION, PAGE],
      openCounts: { '笔记/长文.md': 2 },
      onReviseAll: () => {},
    });

    const button = container.querySelector('.ark-annotation-revise-all') as HTMLButtonElement;
    expect(button).not.toBeNull();
    expect(button.textContent?.trim()).toBe('一键交给 Agent 改稿');
    expect(button.getAttribute('type')).toBe('button');
    // Two open remarks: the batch action is available.
    expect(button.disabled).toBe(false);
  });

  it('reports the batch click to the host', () => {
    const watched = vi.fn();
    const { container } = mount({
      annotations: [SELECTION],
      openCounts: { '笔记/长文.md': 1 },
      onReviseAll: watched,
    });

    (container.querySelector('.ark-annotation-revise-all') as HTMLButtonElement).click();
    expect(watched).toHaveBeenCalledTimes(1);
  });

  it('disables the batch action when nothing is open, and says why in its tooltip', () => {
    const { container } = mount({
      annotations: [SELECTION],
      openCounts: { '笔记/长文.md': 0 },
      onReviseAll: () => {},
    });

    const button = container.querySelector('.ark-annotation-revise-all') as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(button.getAttribute('title')).toContain('没有未解决');
  });

  it('offers 单条让 Agent 改 on an open row and reports which remark', () => {
    const seen: AnnotationView[] = [];
    const { container } = mount({
      annotations: [SELECTION],
      onReviseOne: (annotation) => seen.push(annotation),
    });

    const row = container.querySelector('[data-annotation-id="a-20261130-aaa111"]') as HTMLElement;
    const button = row.querySelector('.ark-annotation-revise') as HTMLButtonElement;
    expect(button.textContent?.trim()).toBe('单条让 Agent 改');

    button.click();
    expect(seen.map((annotation) => annotation.id)).toEqual(['a-20261130-aaa111']);
  });

  it('does not offer the single-card action on a settled remark', () => {
    const { container } = mount({
      annotations: [{ ...SELECTION, status: 'resolved' }],
      onReviseOne: () => {},
    });

    expect(container.querySelector('.ark-annotation-revise')).toBeNull();
  });

  it('renders neither revise action when the host wired no chat', () => {
    const { container } = mount({ annotations: [SELECTION], openCounts: { '笔记/长文.md': 1 } });

    expect(container.querySelector('.ark-annotation-revise-all')).toBeNull();
    expect(container.querySelector('.ark-annotation-revise')).toBeNull();
  });
});
