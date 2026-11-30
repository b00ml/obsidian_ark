import { beforeEach, describe, expect, it, vi } from 'vitest';
import { options, render } from 'preact';
import {
  INLINE_REWRITE_ACTIONS,
  InlineRewriteDialog,
  type InlineRewriteAsk,
  type InlineRewriteDialogProps,
  type InlineRewriteResult,
} from '../components/InlineRewriteDialog';

// Preact defers hook effects through `options.requestAnimationFrame`, whose default fallback is
// a 35ms timer. Point it at one macrotask hop so `flush` deterministically settles
// render -> effect -> promise reactions (the same seam SplitDiffView's tests use).
options.requestAnimationFrame = ((cb: () => void) => setTimeout(() => cb(), 0)) as typeof options.requestAnimationFrame;

/**
 * External-behavior tests for the 微伴写 dialog: what a person sees and what the host's
 * callbacks receive. The model call itself is the host's (`request`), so every test here
 * drives a fake one — the primitive never talks to a server, which is what keeps it
 * host-agnostic (zero `obsidian`, zero Node APIs, no credentials).
 */

const SELECTED = '我们需要把这个功能做得更好一点，让它能够覆盖更多的使用场景。';
const REWRITTEN = '把这个功能做得更扎实，覆盖更多场景。';

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

interface Mounted {
  container: HTMLElement;
  request: ReturnType<typeof vi.fn>;
  onReplace: ReturnType<typeof vi.fn>;
  onInsertBelow: ReturnType<typeof vi.fn>;
  onCancel: ReturnType<typeof vi.fn>;
}

function mount(
  props: Partial<InlineRewriteDialogProps> = {},
  result: InlineRewriteResult = { rewritten: REWRITTEN, model: 'openai/fast' },
): Mounted {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const request = props.request ?? vi.fn(() => Promise.resolve(result));
  const onReplace = vi.fn();
  const onInsertBelow = vi.fn();
  const onCancel = vi.fn();
  render(
    <InlineRewriteDialog
      text={SELECTED}
      request={request as unknown as InlineRewriteDialogProps['request']}
      onReplace={onReplace}
      onInsertBelow={onInsertBelow}
      onCancel={onCancel}
      {...props}
    />,
    container,
  );
  return { container, request: request as ReturnType<typeof vi.fn>, onReplace, onInsertBelow, onCancel };
}

function buttonByText(container: HTMLElement, label: string): HTMLButtonElement {
  const found = [...container.querySelectorAll('button')].find((b) => b.textContent === label);
  expect(found, `no button labelled ${label}`).toBeDefined();
  return found as HTMLButtonElement;
}

function lastAsk(request: ReturnType<typeof vi.fn>): InlineRewriteAsk {
  const call = request.mock.calls.at(-1);
  expect(call, 'the dialog never asked for a rewrite').toBeDefined();
  return call![0] as InlineRewriteAsk;
}

beforeEach(() => {
  document.body.replaceChildren();
});

describe('InlineRewriteDialog · the first suggestion', () => {
  it('asks for a rewrite as soon as it opens, without a click', async () => {
    const { container, request } = mount();
    await flush();

    expect(request).toHaveBeenCalledTimes(1);
    expect(lastAsk(request).action).toBe('polish');
    expect(lastAsk(request).text).toBe(SELECTED);
    expect(container.querySelector('[role="dialog"]')).not.toBeNull();
  });

  it('previews the suggestion against the original at word level and names the model', async () => {
    const { container } = mount();
    await flush();

    const region = container.querySelector('.ark-diff');
    expect(region).not.toBeNull();
    expect(container.textContent).toContain(REWRITTEN);
    // The original side of the preview is the selected passage, not the whole note.
    expect(container.textContent).toContain('覆盖更多的使用场景');
    expect(container.textContent).toContain('openai/fast');
  });

  it('offers the two ways to apply the suggestion, and only then', async () => {
    const gate = deferred<InlineRewriteResult>();
    const { container } = mount({ request: vi.fn(() => gate.promise) });
    await flush();
    // Nothing to apply before a suggestion exists: a button that would edit the note with
    // nothing is disabled, never absent (the footer keeps its shape while loading).
    expect(buttonByText(container, '替换原文').disabled).toBe(true);
    expect(buttonByText(container, '在下方插入').disabled).toBe(true);

    gate.resolve({ rewritten: REWRITTEN, model: 'openai/fast' });
    await flush();

    expect(buttonByText(container, '替换原文').getAttribute('type')).toBe('button');
    expect(buttonByText(container, '在下方插入').getAttribute('type')).toBe('button');
    expect(buttonByText(container, '替换原文').disabled).toBe(false);
    expect(buttonByText(container, '在下方插入').disabled).toBe(false);
  });

  it('reports whichever way the writer chose with the rewritten text', async () => {
    const { container, onReplace, onInsertBelow } = mount();
    await flush();

    buttonByText(container, '在下方插入').click();
    expect(onInsertBelow).toHaveBeenCalledWith(REWRITTEN);
    expect(onReplace).not.toHaveBeenCalled();

    buttonByText(container, '替换原文').click();
    expect(onReplace).toHaveBeenCalledWith(REWRITTEN);
  });

  it('renders the three presets in a fixed order, with the running one pressed', async () => {
    const { container } = mount({ initialAction: 'concise' });
    await flush();

    const presets = [...container.querySelectorAll('[role="group"] button')].map((b) => b.textContent);
    expect(presets).toEqual(['精简', '润色', '扩写']);
    expect(INLINE_REWRITE_ACTIONS).toEqual(['concise', 'polish', 'expand', 'custom']);
    expect(
      [...container.querySelectorAll('[role="group"] button')].map((b) => b.getAttribute('aria-pressed')),
    ).toEqual(['true', 'false', 'false']);
  });
});

describe('InlineRewriteDialog · cancelling', () => {
  it('cancelling while a request is in flight aborts the ask and applies nothing', async () => {
    const gate = deferred<InlineRewriteResult>();
    const request = vi.fn(() => gate.promise);
    const { container, onReplace, onInsertBelow, onCancel } = mount({ request });
    await flush();
    expect(request).toHaveBeenCalledTimes(1);
    const signal = lastAsk(request).signal;
    expect(signal.aborted).toBe(false);

    buttonByText(container, '取消').click();

    expect(signal.aborted).toBe(true);
    expect(onCancel).toHaveBeenCalledTimes(1);

    // The answer arrives after the writer has gone: it must not edit anything.
    gate.resolve({ rewritten: REWRITTEN, model: 'openai/fast' });
    await flush();
    expect(onReplace).not.toHaveBeenCalled();
    expect(onInsertBelow).not.toHaveBeenCalled();
    expect(container.textContent).not.toContain(REWRITTEN);
  });

  it('Esc cancels the same way, so a dismissal never touches the note', async () => {
    const gate = deferred<InlineRewriteResult>();
    const request = vi.fn(() => gate.promise);
    const { onReplace, onInsertBelow, onCancel } = mount({ request });
    await flush();
    const signal = lastAsk(request).signal;

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

    expect(signal.aborted).toBe(true);
    expect(onCancel).toHaveBeenCalledTimes(1);
    gate.resolve({ rewritten: REWRITTEN });
    await flush();
    expect(onReplace).not.toHaveBeenCalled();
    expect(onInsertBelow).not.toHaveBeenCalled();
  });

  it('a failed request shows the reason and offers no way to apply nothing', async () => {
    const { container } = mount({ request: vi.fn(() => Promise.reject(new Error('没有可用的模型'))) });
    await flush();

    expect(container.querySelector('[role="alert"]')?.textContent).toContain('没有可用的模型');
    expect(buttonByText(container, '替换原文').disabled).toBe(true);
    expect(buttonByText(container, '在下方插入').disabled).toBe(true);
  });

  it('an aborted ask that rejects is not reported as an error', async () => {
    const gate = deferred<InlineRewriteResult>();
    const { container } = mount({ request: vi.fn(() => gate.promise) });
    await flush();

    buttonByText(container, '取消').click();
    gate.reject(new DOMException('aborted', 'AbortError'));
    await flush();

    expect(container.querySelector('[role="alert"]')).toBeNull();
  });
});

describe('InlineRewriteDialog · the ask itself', () => {
  it('sends the selected passage and the surrounding context the host supplied', async () => {
    const request = vi.fn(() => Promise.resolve({ rewritten: REWRITTEN, model: 'openai/fast' }));
    mount({
      request,
      contextBefore: '上一段讲的是背景。',
      contextAfter: '下一段讲的是结论。',
      notePath: '笔记/草稿.md',
    });
    await flush();

    const ask = lastAsk(request);
    expect(ask.text).toBe(SELECTED);
    expect(ask.contextBefore).toBe('上一段讲的是背景。');
    expect(ask.contextAfter).toBe('下一段讲的是结论。');
    expect(ask.notePath).toBe('笔记/草稿.md');
  });

  it('switching preset asks again with that action and aborts the previous ask', async () => {
    const first = deferred<InlineRewriteResult>();
    const request = vi.fn(() => first.promise);
    const { container } = mount({ request });
    await flush();
    const firstSignal = lastAsk(request).signal;

    // The preset buttons are the second, third and fourth buttons on screen.
    [...container.querySelectorAll<HTMLButtonElement>('[role="group"] button')][2].click();
    await flush();

    expect(request).toHaveBeenCalledTimes(2);
    expect(lastAsk(request).action).toBe('expand');
    expect(firstSignal.aborted).toBe(true);
  });

  it('a stale answer that lands after a newer ask never replaces the newer suggestion', async () => {
    const slow = deferred<InlineRewriteResult>();
    const fast = deferred<InlineRewriteResult>();
    const request = vi
      .fn()
      .mockImplementationOnce(() => slow.promise)
      .mockImplementationOnce(() => fast.promise);
    const { container } = mount({ request });
    await flush();

    [...container.querySelectorAll<HTMLButtonElement>('[role="group"] button')][1].click();
    await flush();
    fast.resolve({ rewritten: '第二次的改写' });
    await flush();
    expect(container.textContent).toContain('第二次的改写');

    slow.resolve({ rewritten: '第一次的改写' });
    await flush();
    expect(container.textContent).toContain('第二次的改写');
    expect(container.textContent).not.toContain('第一次的改写');
  });

  it('a custom instruction travels as the ask, and Enter submits it', async () => {
    const request = vi.fn(() => Promise.resolve({ rewritten: REWRITTEN, model: 'openai/fast' }));
    const { container } = mount({ request });
    await flush();

    const input = container.querySelector<HTMLInputElement>('input[type="text"]') as HTMLInputElement;
    input.value = '改成更短的清单体';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await flush();

    expect(lastAsk(request).action).toBe('custom');
    expect(lastAsk(request).instruction).toBe('改成更短的清单体');
  });

  it('a blank custom instruction sends nothing at all', async () => {
    const request = vi.fn(() => Promise.resolve({ rewritten: REWRITTEN, model: 'openai/fast' }));
    const { container } = mount({ request });
    await flush();
    const callsBefore = request.mock.calls.length;

    const input = container.querySelector<HTMLInputElement>('input[type="text"]') as HTMLInputElement;
    input.value = '   ';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await flush();

    expect(request.mock.calls.length).toBe(callsBefore);
    expect(container.querySelector('[role="alert"]')).toBeNull();
  });

  it('a suggestion identical to the original cannot be applied (nothing would change)', async () => {
    const { container } = mount({ request: vi.fn(() => Promise.resolve({ rewritten: SELECTED })) });
    await flush();

    expect(buttonByText(container, '替换原文').disabled).toBe(true);
    expect(buttonByText(container, '在下方插入').disabled).toBe(true);
  });

  it('unmounting while a request is in flight makes its answer unusable', async () => {
    const gate = deferred<InlineRewriteResult>();
    const { container, request } = mount({ request: vi.fn(() => gate.promise) });
    await flush();
    const signal = lastAsk(request).signal;

    // The host tears the dialog down — a note switch, a tab change.
    render(null, container);
    expect(signal.aborted).toBe(true);

    gate.resolve({ rewritten: REWRITTEN });
    await flush();
    expect(container.textContent).not.toContain(REWRITTEN);
  });
});
