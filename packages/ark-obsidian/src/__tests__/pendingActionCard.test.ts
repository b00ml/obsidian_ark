import { JSDOM } from 'jsdom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { PendingAction } from '../chatModel';
import { APPROVE_LABEL, REASON_PLACEHOLDER, REJECT_LABEL, renderPendingAction } from '../pendingActionCard';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;

function action(overrides: Partial<PendingAction> = {}): PendingAction {
  return {
    action_id: 'a1',
    tool: 'mcp__demo__append_record',
    arguments: { text: 'x' },
    summary: '调用外部工具 demo/append_record，请确认是否执行。',
    state: 'pending',
    ...overrides,
  };
}

function draw(pending = action()) {
  const container = doc.createElement('div');
  doc.body.appendChild(container);
  const approve = vi.fn();
  const reject = vi.fn();
  // Preact 10 resolves host nodes against the ambient `document`, and a node-env test has
  // none until it pins one — so the test pins its own jsdom around the mount. Inside Obsidian
  // the ambient document is always the view's document, so production needs no such pin.
  const globals = globalThis as { document?: Document };
  const previous = globals.document;
  globals.document = doc;
  try {
    renderPendingAction(container, pending, { approve, reject });
  } finally {
    globals.document = previous;
  }
  return { container, approve, reject };
}

beforeEach(() => {
  doc.body.replaceChildren();
});

describe('the confirmation card', () => {
  it('offers both decisions, and reports the one that was clicked', () => {
    const { container, approve, reject } = draw();

    const buttons = [...container.querySelectorAll('button')];
    expect(buttons.map((b) => b.textContent)).toEqual([APPROVE_LABEL, REJECT_LABEL]);

    buttons[0].click();
    buttons[1].click();
    // No note was typed, so the decision travels without one.
    expect(approve).toHaveBeenCalledWith('a1', undefined);
    expect(reject).toHaveBeenCalledWith('a1', undefined);
  });

  // The regression this file exists for: the server sends `arguments` as a JSON object, the card
  // called `.trim()` on it, and the exception happened before the buttons were built - so the
  // user saw a card they could not answer.
  it('keeps its buttons when the arguments are the object the server really sends', () => {
    const { container } = draw(action({ arguments: { path: '笔记/三体.md', mode: 'create' } }));

    expect(container.querySelectorAll('button')).toHaveLength(2);
    const shown = container.querySelector('.ark-pending-action-args')?.textContent ?? '';
    expect(shown).toContain('笔记/三体.md');
  });

  it('keeps its buttons when the arguments are missing entirely', () => {
    const { container } = draw(action({ arguments: undefined }));
    expect(container.querySelectorAll('button')).toHaveLength(2);
    expect(container.querySelector('.ark-pending-action-details')).toBeNull();
  });

  it('keeps its buttons when the arguments are an empty object', () => {
    const { container } = draw(action({ arguments: {} }));
    expect(container.querySelectorAll('button')).toHaveLength(2);
    expect(container.querySelector('.ark-pending-action-details')).toBeNull();
  });

  it('leads with the summary, and falls back to the tool name without one', () => {
    const withSummary = draw();
    expect(withSummary.container.querySelector('.ark-pending-action-title')?.textContent)
      .toContain('append_record');

    const without = draw(action({ summary: undefined }));
    expect(without.container.querySelector('.ark-pending-action-title')?.textContent)
      .toBe('确认：mcp__demo__append_record');
  });

  it('shows the decided state instead of buttons once the call is settled', () => {
    const { container } = draw(action({ state: 'approved' }));

    expect(container.querySelectorAll('button')).toHaveLength(0);
    expect(container.querySelector('.ark-pending-action-status')?.textContent).toBe('approved');
  });

  describe('the optional note', () => {
    function reasonBox(container: HTMLElement): HTMLTextAreaElement {
      const box = container.querySelector<HTMLTextAreaElement>('.ark-pending-action-reason');
      expect(box).not.toBeNull();
      return box as HTMLTextAreaElement;
    }

    it('offers one input in the pending state, for either decision', () => {
      const { container } = draw();

      const box = reasonBox(container);
      expect(box.tagName).toBe('TEXTAREA');
      expect(box.placeholder).toBe(REASON_PLACEHOLDER);
    });

    it('travels with the decision that was clicked', () => {
      const { container, approve, reject } = draw();
      reasonBox(container).value = '收件人错了，改成张三再提';

      [...container.querySelectorAll('button')].forEach((b) => b.click());

      expect(approve).toHaveBeenCalledWith('a1', '收件人错了，改成张三再提');
      expect(reject).toHaveBeenCalledWith('a1', '收件人错了，改成张三再提');
    });

    it('sends nothing when the box is blank, so the request stays the old shape', () => {
      const { container, approve } = draw();
      reasonBox(container).value = '   \n\t ';

      [...container.querySelectorAll('button')].forEach((b) => b.click());

      expect(approve).toHaveBeenCalledWith('a1', undefined);
    });

    it('is not there once the call is settled', () => {
      const { container } = draw(action({ state: 'rejected' }));

      expect(container.querySelector('.ark-pending-action-reason')).toBeNull();
    });
  });
});
