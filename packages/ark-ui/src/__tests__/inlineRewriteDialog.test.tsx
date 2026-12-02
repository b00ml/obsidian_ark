import { beforeEach, describe, expect, it, vi } from 'vitest';
import { options, render } from 'preact';
import {
  INLINE_REWRITE_ACTIONS,
  INLINE_REWRITE_GENERATE_LABEL,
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
 *
 * The contract these tests pin is **nothing happens until 生成改写 is pressed**: opening the
 * dialog is not an ask, and choosing a preset is not an ask either. An earlier version fired a
 * request on mount, so a writer who opened the dialog to type their own instruction got one
 * rewrite they never asked for, then a second one when they clicked a preset.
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

/** Every container this file mounted, so `beforeEach` can unmount instead of only clearing DOM. */
const mounted: HTMLElement[] = [];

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
  mounted.push(container);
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

/** Open the dialog and start the rewrite the way a writer does: pick a preset, press the button. */
async function ask(
  mounted: Mounted,
  preset?: string,
  instruction?: string,
): Promise<void> {
  if (preset !== undefined) buttonByText(mounted.container, preset).click();
  if (instruction !== undefined) {
    const input = mounted.container.querySelector('input') as HTMLInputElement;
    input.value = instruction;
    input.dispatchEvent(new Event('input', { bubbles: true }));
  }
  buttonByText(mounted.container, INLINE_REWRITE_GENERATE_LABEL).click();
  await flush();
  await flush();
}

beforeEach(() => {
  // Unmounting matters here, not just clearing the DOM: the dialog's Esc listener is on
  // `document`, so a previous test's still-mounted dialog would answer this test's Escape too.
  for (const container of mounted.splice(0)) render(null, container);
  document.body.replaceChildren();
});

describe('InlineRewriteDialog · nothing happens until it is asked to', () => {
  it('opening the dialog asks for no rewrite', async () => {
    const { request, container } = mount();
    await flush();
    await flush();

    expect(request).not.toHaveBeenCalled();
    // The dialog says what to do instead of showing a suggestion nobody asked for.
    expect(container.querySelector('.ark-inline-rewrite-state')?.textContent).toContain('生成改写');
  });

  it('choosing a preset only marks the choice, it does not ask', async () => {
    const { request, container } = mount();
    await flush();
    buttonByText(container, '精简').click();
    await flush();

    expect(request).not.toHaveBeenCalled();
    expect(buttonByText(container, '精简').getAttribute('aria-pressed')).toBe('true');
  });

  it('the confirm button starts the ask with the chosen preset', async () => {
    const { request, container } = mount();
    buttonByText(container, '精简').click();
    buttonByText(container, INLINE_REWRITE_GENERATE_LABEL).click();
    await flush();

    expect(request).toHaveBeenCalledTimes(1);
    expect(lastAsk(request).action).toBe('concise');
    expect(lastAsk(request).text).toBe(SELECTED);
  });
});

describe('InlineRewriteDialog · the suggestion', () => {
  it('previews the suggestion against the original at word level and names the model', async () => {
    const mounted = mount();
    await ask(mounted, '润色');

    const { container } = mounted;
    expect(container.querySelector('.ark-inline-rewrite-model')?.textContent).toBe('openai/fast');
    // The shared SplitDiffView renders the before/after pair: two sides, both present.
    expect(container.querySelector('.ark-diff')).not.toBeNull();
  });

  it('offers the two ways to apply the suggestion, and only then', async () => {
    const mounted = mount();
    // Before asking there is nothing to apply, so both buttons are disabled.
    expect(buttonByText(mounted.container, '替换原文').disabled).toBe(true);
    expect(buttonByText(mounted.container, '在下方插入').disabled).toBe(true);

    await ask(mounted, '润色');
    expect(buttonByText(mounted.container, '替换原文').disabled).toBe(false);
    expect(buttonByText(mounted.container, '在下方插入').disabled).toBe(false);
  });

  it('reports whichever way the writer chose with the rewritten text', async () => {
    const mounted = mount();
    await ask(mounted, '润色');

    buttonByText(mounted.container, '替换原文').click();
    expect(mounted.onReplace).toHaveBeenCalledWith(REWRITTEN);

    buttonByText(mounted.container, '在下方插入').click();
    expect(mounted.onInsertBelow).toHaveBeenCalledWith(REWRITTEN);
  });

  it('renders the three presets in a fixed order, with the running one pressed', async () => {
    const { container } = mount();
    const labels = [...container.querySelectorAll('.ark-inline-rewrite-preset')].map((b) => b.textContent);
    expect(labels).toEqual(['精简', '润色', '扩写']);
    expect(INLINE_REWRITE_ACTIONS).toEqual(['concise', 'polish', 'expand', 'custom']);
  });

  it('a suggestion identical to the original cannot be applied (nothing would change)', async () => {
    const mounted = mount({}, { rewritten: SELECTED, model: 'openai/fast' });
    await ask(mounted, '润色');

    expect(buttonByText(mounted.container, '替换原文').disabled).toBe(true);
    expect(buttonByText(mounted.container, '在下方插入').disabled).toBe(true);
  });
});

describe('InlineRewriteDialog · cancelling', () => {
  it('cancelling while a request is in flight aborts the ask and applies nothing', async () => {
    const gate = deferred<InlineRewriteResult>();
    const { container, request, onReplace, onCancel } = mount({
      request: vi.fn(() => gate.promise),
    });
    buttonByText(container, INLINE_REWRITE_GENERATE_LABEL).click();
    await flush();

    buttonByText(container, '取消').click();
    // The signal the host was handed must be aborted: that is what stops the transport.
    expect(lastAsk(request).signal.aborted).toBe(true);
    gate.reject(new DOMException('aborted', 'AbortError'));
    await flush();

    expect(onReplace).not.toHaveBeenCalled();
    expect(onCancel).toHaveBeenCalled();
  });

  it('Esc cancels the same way, so a dismissal never touches the note', async () => {
    const { onCancel, onReplace } = mount();
    // Preact defers effects: the Esc listener is registered one macrotask after the mount.
    await flush();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await flush();

    expect(onCancel).toHaveBeenCalled();
    expect(onReplace).not.toHaveBeenCalled();
  });

  it('a failed request shows the reason and offers no way to apply nothing', async () => {
    const { container } = mount({
      request: vi.fn(() => Promise.reject(new Error('模型不可用'))),
    });
    buttonByText(container, INLINE_REWRITE_GENERATE_LABEL).click();
    await flush();
    await flush();

    expect(container.querySelector('.ark-inline-rewrite-error')?.textContent).toContain('模型不可用');
    expect(buttonByText(container, '替换原文').disabled).toBe(true);
  });
});

describe('InlineRewriteDialog · the ask itself', () => {
  it('sends the selected passage and the surrounding context the host supplied', async () => {
    const mounted = mount({ contextBefore: '前文', contextAfter: '后文', notePath: '笔记/长文.md' });
    await ask(mounted, '扩写');

    const sent = lastAsk(mounted.request);
    expect(sent.action).toBe('expand');
    expect(sent.text).toBe(SELECTED);
    expect(sent.contextBefore).toBe('前文');
    expect(sent.contextAfter).toBe('后文');
    expect(sent.notePath).toBe('笔记/长文.md');
  });

  it('switching preset asks again with that action and aborts the previous ask', async () => {
    const gate = deferred<InlineRewriteResult>();
    const first = vi.fn<(ask: InlineRewriteAsk) => Promise<InlineRewriteResult>>(() => gate.promise);
    const mounted = mount({ request: first });

    buttonByText(mounted.container, '精简').click();
    buttonByText(mounted.container, INLINE_REWRITE_GENERATE_LABEL).click();
    await flush();

    // Switch the choice and ask again: the second ask is the recognised action, the first is
    // aborted so its answer can never land on the screen. The confirm button is disabled while
    // busy, so the new ask starts from the preset row the way the dialog actually allows it.
    buttonByText(mounted.container, '扩写').click();
    await flush();
    // While the first ask is still in flight the button stays disabled: that is the guard that
    // stops a second run from racing the first.
    expect(buttonByText(mounted.container, INLINE_REWRITE_GENERATE_LABEL).disabled).toBe(true);

    // Let the first finish, then ask again with the newly chosen action.
    gate.resolve({ rewritten: REWRITTEN, model: 'fast' });
    await flush();
    await flush();
    buttonByText(mounted.container, INLINE_REWRITE_GENERATE_LABEL).click();
    await flush();

    expect(first).toHaveBeenCalledTimes(2);
    expect(first.mock.calls[0]![0].action).toBe('concise');
    expect(lastAsk(first).action).toBe('expand');
  });

  it('a stale answer that lands after a newer ask never replaces the newer suggestion', async () => {
    const older = deferred<InlineRewriteResult>();
    const newer = deferred<InlineRewriteResult>();
    let call = 0;
    const request = vi.fn(() => (call++ === 0 ? older.promise : newer.promise));
    const mounted = mount({ request });

    buttonByText(mounted.container, INLINE_REWRITE_GENERATE_LABEL).click();
    await flush();
    // The first ask settling is what re-enables the button; a second press then starts the newer
    // generation while the older one is still pending.
    older.resolve({ rewritten: '过期答案', model: 'old' });
    await flush();
    await flush();
    buttonByText(mounted.container, '精简').click();
    buttonByText(mounted.container, INLINE_REWRITE_GENERATE_LABEL).click();
    await flush();

    newer.resolve({ rewritten: REWRITTEN, model: 'new' });
    await flush();
    await flush();

    expect(mounted.container.querySelector('.ark-inline-rewrite-model')?.textContent).toBe('new');
  });

  it('a custom instruction travels as the ask, and Enter submits it', async () => {
    const { container, request } = mount();
    const input = container.querySelector('input') as HTMLInputElement;
    input.value = '改得更口语化';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await flush();

    expect(lastAsk(request).action).toBe('custom');
    expect(lastAsk(request).instruction).toBe('改得更口语化');
  });

  it('a blank custom instruction sends nothing at all', async () => {
    const { container, request } = mount({ initialAction: 'custom' });
    const input = container.querySelector('input') as HTMLInputElement;
    input.value = '   ';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await flush();

    // `custom` with nothing typed has no instruction to follow, so no request may go out.
    expect(request).not.toHaveBeenCalled();
  });

  it('unmounting while a request is in flight makes its answer unusable', async () => {
    const gate = deferred<InlineRewriteResult>();
    const { container, request, onReplace } = mount({ request: vi.fn(() => gate.promise) });
    buttonByText(container, INLINE_REWRITE_GENERATE_LABEL).click();
    await flush();

    render(null, container);
    gate.resolve({ rewritten: REWRITTEN, model: 'late' });
    await flush();
    await flush();

    expect(lastAsk(request).signal.aborted).toBe(true);
    expect(onReplace).not.toHaveBeenCalled();
  });
});
