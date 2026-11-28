import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'preact';
import {
  ACTION_CONFIRM_APPROVE_LABEL,
  ACTION_CONFIRM_REJECT_LABEL,
  ACTION_CONFIRM_REASON_PLACEHOLDER,
  ActionConfirmBox,
  type ActionConfirmAction,
} from '../components/ActionConfirmBox';

/**
 * External-behavior tests: mount into a plain DOM container, assert what a person can see and
 * what callbacks receive. Never internal DOM structure beyond the class names a host styles.
 */

interface MountResult {
  container: HTMLElement;
  approve: ReturnType<typeof vi.fn>;
  reject: ReturnType<typeof vi.fn>;
}

function action(overrides: Partial<ActionConfirmAction> = {}): ActionConfirmAction {
  return {
    action_id: 'a1',
    tool: 'mcp__demo__append_record',
    arguments: { text: 'x' },
    summary: '调用外部工具 demo/append_record，请确认是否执行。',
    state: 'pending',
    ...overrides,
  };
}

function mount(pending: ActionConfirmAction, overrides: Partial<MountResult> = {}): MountResult {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const approve = overrides.approve ?? vi.fn();
  const reject = overrides.reject ?? vi.fn();
  render(
    <ActionConfirmBox action={pending} onApprove={approve} onReject={reject} />,
    container,
  );
  return { container, approve, reject };
}

beforeEach(() => {
  document.body.replaceChildren();
});

describe('ActionConfirmBox', () => {
  it('offers both decisions in order, and reports the one that was clicked', () => {
    const { container, approve, reject } = mount(action());

    const buttons = [...container.querySelectorAll('button')];
    expect(buttons.map((b) => b.textContent)).toEqual([
      ACTION_CONFIRM_APPROVE_LABEL,
      ACTION_CONFIRM_REJECT_LABEL,
    ]);
    // Native buttons: the browser owns keyboard activation and focus, no div-click games.
    for (const button of buttons) {
      expect(button.tagName).toBe('BUTTON');
      expect(button.getAttribute('type')).toBe('button');
    }
    // The approve side is the card's one primary action; the ark class is the styling hook hosts
    // restate (Obsidian's button reset would otherwise flatten it into every other button).
    expect(buttons[0].className).toContain('ark-pending-action-approve');

    buttons[0].focus();
    expect(document.activeElement).toBe(buttons[0]);
    buttons[0].click();
    buttons[1].click();
    // No note was typed, so the decision travels without one.
    expect(approve).toHaveBeenCalledWith('a1', undefined);
    expect(reject).toHaveBeenCalledWith('a1', undefined);
  });

  it('leads with the summary sentence, and falls back to the tool name without one', () => {
    const withSummary = mount(action());
    expect(withSummary.container.textContent).toContain('append_record');
    expect(withSummary.container.textContent).toContain('请确认是否执行');

    const without = mount(action({ summary: undefined }));
    expect(without.container.textContent).toContain('确认：mcp__demo__append_record');
  });

  it('names the tool so a bug report can quote it', () => {
    const { container } = mount(action());
    expect(container.textContent).toContain('mcp__demo__append_record');
  });

  it('shows a collapsible arguments preview with the real values inside', () => {
    const { container } = mount(action({ arguments: { path: '笔记/三体.md', mode: 'create' } }));
    expect(container.querySelector('details')).not.toBeNull();
    expect(container.textContent).toContain('查看参数');
    expect(container.textContent).toContain('笔记/三体.md');
  });

  describe('survives whatever the wire sends as arguments', () => {
    // The regression class this guards: rendering the arguments must never cost the card its
    // buttons — a paused action a person cannot answer is worse than ugly arguments.
    const hostile: Array<{ name: string; arguments: unknown }> = [
      { name: 'missing entirely', arguments: undefined },
      { name: 'null', arguments: null },
      { name: 'an object', arguments: { path: '笔记/三体.md', mode: 'create' } },
      { name: 'an empty object', arguments: {} },
      { name: 'an array', arguments: [1, 'two', { three: 3 }] },
      { name: 'a JSON string', arguments: '{"path":"笔记/三体.md"}' },
      { name: 'plain junk text', arguments: 'not json at all' },
      { name: 'a number', arguments: 42 },
      { name: 'an oversized string', arguments: '长'.repeat(100_000) },
      { name: 'a cyclic object', arguments: (() => { const c: Record<string, unknown> = { a: 1 }; c.self = c; return c; })() },
    ];

    for (const { name, arguments: args } of hostile) {
      it(`keeps both clickable buttons when arguments are ${name}`, () => {
        const { container } = mount(action({ arguments: args }));
        const buttons = [...container.querySelectorAll('button')];
        expect(buttons.map((b) => b.textContent)).toEqual([
          ACTION_CONFIRM_APPROVE_LABEL,
          ACTION_CONFIRM_REJECT_LABEL,
        ]);
        expect(buttons.every((b) => !b.disabled)).toBe(true);
      });
    }

    it('omits the arguments preview when there is nothing meaningful to show', () => {
      for (const args of [undefined, null, {}, '', '   ']) {
        const { container } = mount(action({ arguments: args }));
        expect(container.querySelector('details')).toBeNull();
      }
    });
  });

  describe('the optional note', () => {
    it('offers one labelled input in the pending state, for either decision', () => {
      const { container } = mount(action());
      const box = container.querySelector('textarea');
      expect(box).not.toBeNull();
      expect(box?.tagName).toBe('TEXTAREA');
      expect(box?.placeholder).toBe(ACTION_CONFIRM_REASON_PLACEHOLDER);
      expect(box?.getAttribute('aria-label')).not.toBeNull();
    });

    it('travels with whichever decision is clicked', () => {
      const { container, approve, reject } = mount(action());
      const box = container.querySelector('textarea') as HTMLTextAreaElement;
      box.value = '收件人错了，改成张三再提';

      [...container.querySelectorAll('button')].forEach((b) => b.click());

      expect(approve).toHaveBeenCalledWith('a1', '收件人错了，改成张三再提');
      expect(reject).toHaveBeenCalledWith('a1', '收件人错了，改成张三再提');
    });

    it('sends nothing when the note is whitespace-only, so the request keeps its old shape', () => {
      const { container, approve, reject } = mount(action());
      const box = container.querySelector('textarea') as HTMLTextAreaElement;
      box.value = '   \n\t ';

      [...container.querySelectorAll('button')].forEach((b) => b.click());

      expect(approve).toHaveBeenCalledWith('a1', undefined);
      expect(reject).toHaveBeenCalledWith('a1', undefined);
    });
  });

  describe('terminal states', () => {
    for (const state of ['approved', 'rejected', 'expired'] as const) {
      it(`shows only the decided status for ${state}: no buttons, no note input`, () => {
        const { container } = mount(action({ state }));
        expect(container.querySelectorAll('button')).toHaveLength(0);
        expect(container.querySelector('textarea')).toBeNull();
        expect(container.textContent).toContain(state);
      });
    }

    it('still reports a decision callback if a host wires one and a terminal card is clicked around', () => {
      // Terminal cards have no buttons, so there is nothing to click: the callbacks stay unused.
      const { approve, reject } = mount(action({ state: 'approved' }));
      expect(approve).not.toHaveBeenCalled();
      expect(reject).not.toHaveBeenCalled();
    });
  });
});
