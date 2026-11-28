import { JSDOM } from 'jsdom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FEEDBACK_CATEGORIES, renderTurnFeedback, type TurnFeedbackDeps } from '../turnFeedback';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;

/** A full server record: every field the component or panel could read is present. */
const savedRecord = {
  turn_id: 'turn-1',
  rating: 'down' as const,
  category: '答非所问',
  reason: '引用了不存在的笔记',
  session_id: 'sess-1',
  recorded_at: '2026-11-28T00:00:00+00:00',
  trace_path: '.ark/traces/2026-11-28/turn-1.json',
};

function makeDeps(): TurnFeedbackDeps & {
  submit: ReturnType<typeof vi.fn>;
  verifySources: ReturnType<typeof vi.fn>;
} {
  return {
    submit: vi.fn().mockResolvedValue(undefined),
    verifySources: vi.fn(),
  };
}

function render(deps = makeDeps()) {
  const container = doc.createElement('div');
  doc.body.appendChild(container);
  const root = renderTurnFeedback(container, deps);
  return {
    root,
    container,
    deps,
    up: root.querySelector<HTMLButtonElement>('.ark-feedback-up')!,
    down: root.querySelector<HTMLButtonElement>('.ark-feedback-down')!,
    verify: root.querySelector<HTMLButtonElement>('.ark-feedback-verify')!,
    submitBtn: root.querySelector<HTMLButtonElement>('.ark-feedback-submit')!,
    form: root.querySelector<HTMLElement>('.ark-turn-feedback-form')!,
    status: root.querySelector<HTMLElement>('.ark-feedback-status')!,
    category: root.querySelector<HTMLSelectElement>('.ark-feedback-category')!,
    reason: root.querySelector<HTMLInputElement>('.ark-feedback-reason')!,
  };
}

beforeEach(() => {
  doc.body.replaceChildren();
});

describe('renderTurnFeedback', () => {
  it('renders the two ratings and the source-check action', () => {
    const view = render();
    expect(view.up.textContent).toContain('有帮助');
    expect(view.down.textContent).toContain('有问题');
    expect(view.verify.textContent).toBe('核查源笔记');
    expect(view.form.hidden).toBe(true);
    expect([...view.category.options].map((option) => option.value)).toEqual([
      ...FEEDBACK_CATEGORIES,
    ]);
  });

  it('posts a thumb-up immediately without touching the form', async () => {
    const view = render();
    view.up.click();
    await vi.waitFor(() => expect(view.deps.submit).toHaveBeenCalledTimes(1));

    expect(view.deps.submit).toHaveBeenCalledWith({ rating: 'up' });
    expect(view.root.classList.contains('ark-turn-feedback-done')).toBe(true);
    expect(view.status.textContent).toContain('已收到反馈');
    expect(view.form.hidden).toBe(true);
  });

  it('opens the form on thumb-down and submits rating, category and reason', async () => {
    const view = render();
    view.down.click();
    expect(view.form.hidden).toBe(false);

    view.reason.value = '漏了关键出处';
    view.submitBtn.click();
    await vi.waitFor(() => expect(view.deps.submit).toHaveBeenCalledTimes(1));

    expect(view.deps.submit).toHaveBeenCalledWith({
      rating: 'down',
      category: FEEDBACK_CATEGORIES[0],
      reason: '漏了关键出处',
    });
    expect(view.root.classList.contains('ark-turn-feedback-done')).toBe(true);
  });

  it('omits the reason when the user left it blank, but keeps the category', async () => {
    const view = render();
    view.down.click();
    view.submitBtn.click();
    await vi.waitFor(() => expect(view.deps.submit).toHaveBeenCalledTimes(1));

    expect(view.deps.submit).toHaveBeenCalledWith({
      rating: 'down',
      category: FEEDBACK_CATEGORIES[0],
    });
  });

  it('ignores a second click while a submit is in flight', async () => {
    const holder: { release?: () => void } = {};
    const deps = makeDeps();
    deps.submit.mockImplementation(
      () => new Promise<void>((resolve) => {
        holder.release = resolve;
      })
    );
    const view = render(deps);
    view.up.click();
    view.up.click();
    holder.release?.();
    await vi.waitFor(() => expect(view.root.classList.contains('ark-turn-feedback-done')).toBe(true));

    expect(deps.submit).toHaveBeenCalledTimes(1);
  });

  it('re-enables the form with an inline message when the server refuses', async () => {
    const deps = makeDeps();
    deps.submit.mockRejectedValue(new Error('500: boom'));
    const view = render(deps);
    view.up.click();
    await vi.waitFor(() => expect(view.root.classList.contains('ark-turn-feedback-error')).toBe(true));

    expect(view.root.classList.contains('ark-turn-feedback-done')).toBe(false);
    expect(view.status.textContent).toContain('500: boom');
    expect(view.up.disabled).toBe(false);
  });

  it('starts the source-check follow-up through the host callback', () => {
    const view = render();
    view.verify.click();
    expect(view.deps.verifySources).toHaveBeenCalledTimes(1);
  });
});

describe('saved record fixture', () => {
  it('carries the fields the panel reads (turn_id, trace_path)', () => {
    expect(savedRecord.turn_id).toBeTruthy();
    expect(typeof savedRecord.trace_path).toBe('string');
    expect(['up', 'down']).toContain(savedRecord.rating);
  });
});
