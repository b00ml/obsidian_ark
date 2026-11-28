import { JSDOM } from 'jsdom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AssistantMessage, ToolCall } from '../chatModel';
import { ChatPanel, NEW_MESSAGE_CLASS, isAssistantMessage, shouldAnimate } from '../chatPanel';
import type { NoteReference } from '../chatClient';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;

function makePanel() {
  const root = doc.createElement('div');
  root.className = 'ark-messages';
  doc.body.appendChild(root);

  const renderMarkdown = vi.fn();
  const linkify = vi.fn();
  const toggleToolCall = vi.fn<(callId: string) => ToolCall | undefined>();
  const openNote = vi.fn();
  const renderTurnFeedback = vi.fn();
  const panel = new ChatPanel({ renderMarkdown, linkify, toggleToolCall, openNote, renderTurnFeedback });
  panel.mount(root);
  return { root, panel, renderMarkdown, linkify, toggleToolCall, openNote, renderTurnFeedback };
}

function assistant(content: string, toolCalls: ToolCall[] = [], references?: NoteReference[]): AssistantMessage {
  return { role: 'assistant', content, toolCalls, ...(references ? { references } : {}) };
}

function countNodes(el: HTMLElement): number {
  return el.querySelectorAll('*').length;
}

beforeEach(() => {
  doc.body.replaceChildren();
});

describe('isAssistantMessage / shouldAnimate', () => {
  it('distinguishes the two message shapes', () => {
    expect(isAssistantMessage(assistant('a'))).toBe(true);
    expect(isAssistantMessage({ role: 'user', content: 'a' })).toBe(false);
    expect(isAssistantMessage({ role: 'assistant', content: 'a' })).toBe(false);
  });

  it('animates only messages the user has not seen', () => {
    expect(shouldAnimate(0, 0)).toBe(true);
    expect(shouldAnimate(3, 4)).toBe(false);
    expect(shouldAnimate(4, 4)).toBe(true);
  });
});

describe('appendMessage', () => {
  it('renders a user bubble with the entry class only when animating', () => {
    const { root, panel } = makePanel();
    const first = panel.appendMessage({ role: 'user', content: 'hi' }, { animate: true })!;
    const second = panel.appendMessage({ role: 'user', content: 'again' }, { animate: false })!;

    expect(first.classList.contains('ark-message-user')).toBe(true);
    expect(first.classList.contains(NEW_MESSAGE_CLASS)).toBe(true);
    expect(second.classList.contains(NEW_MESSAGE_CLASS)).toBe(false);
    expect(second.querySelector('.ark-message-content')?.textContent).toBe('again');
    expect(root.children).toHaveLength(2);
  });

  it('hands a non-live assistant message to the markdown renderer', () => {
    const { panel, renderMarkdown } = makePanel();
    panel.appendMessage(assistant('**bold**'), { animate: false });

    expect(renderMarkdown).toHaveBeenCalledTimes(1);
    const [container, markdown] = renderMarkdown.mock.calls[0]!;
    expect(markdown).toBe('**bold**');
    expect((container as HTMLElement).className).toBe('ark-message-content');
  });

  it('keeps a live assistant bubble as plain text and appends into it', () => {
    const { root, panel, renderMarkdown } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;

    expect(panel.hasLiveBubble).toBe(true);
    panel.appendDelta('Hello');
    panel.appendDelta(' world');

    const content = msgEl.querySelector('.ark-message-content')!;
    expect(content.textContent).toBe('Hello world');
    // Plain text while streaming: the renderer runs once, at the end of the turn.
    expect(renderMarkdown).not.toHaveBeenCalled();
    expect(msgEl.classList.contains(NEW_MESSAGE_CLASS)).toBe(true);

    panel.finishTurn();
    expect(renderMarkdown).toHaveBeenCalledWith(content, 'Hello world');
    expect(root.children).toHaveLength(1);
  });

  it('does not touch the DOM when appending 200 tokens', () => {
    const { root, panel } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    const before = countNodes(root);

    for (let i = 0; i < 200; i++) panel.appendDelta('x');

    expect(countNodes(root)).toBe(before);
    expect(root.children).toHaveLength(1);
    expect(msgEl.querySelector('.ark-message-content')).not.toBeNull();
    expect(panel.liveText).toHaveLength(200);
  });

  it('links note paths in user prompts', () => {
    const { panel, linkify } = makePanel();
    panel.appendMessage({ role: 'user', content: 'regarding a/b.md' }, { animate: false });
    expect(linkify).toHaveBeenCalledTimes(1);
  });
});

describe('ensureLiveBubble', () => {
  it('draws the bubble for a turn that has none yet', () => {
    const { root, panel } = makePanel();
    panel.ensureLiveBubble(0, assistant(''));

    expect(root.children).toHaveLength(1);
    expect(panel.hasLiveBubble).toBe(true);
    expect(root.children[0]!.classList.contains(NEW_MESSAGE_CLASS)).toBe(true);
  });

  it('reuses the bubble already on screen instead of appending a second one', () => {
    const { root, panel } = makePanel();
    panel.appendMessage(assistant('partial'), { animate: false });
    panel.ensureLiveBubble(0, assistant('partial'));

    expect(root.children).toHaveLength(1);
    panel.appendDelta(' more');
    expect(panel.liveText).toBe('partial more');
  });

  it('is a no-op when the bubble is already the append target', () => {
    const { root, panel } = makePanel();
    panel.appendMessage(assistant(''), { animate: true, live: true });
    const nodes = countNodes(root);

    panel.ensureLiveBubble(0, assistant(''));

    expect(countNodes(root)).toBe(nodes);
  });
});

describe('the trace', () => {
  const call: ToolCall = {
    call_id: 'c1',
    tool: 'mcp__ark-core__search',
    arguments: '{"query":"三体"}',
    expanded: false,
  };

  function header(msgEl: HTMLElement): string {
    return msgEl.querySelector('.ark-trace-summary')?.textContent ?? '';
  }

  it('appends one step per call and fills the result into it', () => {
    const { panel } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addToolCall(call);

    const step = msgEl.querySelector('.ark-trace-step')!;
    expect(msgEl.querySelectorAll('.ark-trace')).toHaveLength(1);
    // Named the way the user reads it, not `mcp__ark-core__search`.
    expect(step.querySelector('.ark-trace-step-label')?.textContent).toBe('检索');
    expect(step.querySelector('.ark-trace-step-detail')?.textContent).toBe('query=三体');
    expect(step.getAttribute('data-status')).toBe('running');
    expect(header(msgEl)).toBe('运行轨迹 · 1 次工具');

    panel.setToolResult({ ...call, result: { ok: true, result: '3 notes' } });

    // Same element, filled in place: nothing was rebuilt.
    expect(msgEl.querySelector('.ark-trace-step')).toBe(step);
    expect(step.getAttribute('data-status')).toBe('ok');
  });

  it('says a step failed without being expanded', () => {
    const { panel } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addToolCall(call);
    panel.setToolResult({ ...call, result: { ok: false, result: 'Error: no such note\nmore' } });

    const step = msgEl.querySelector('.ark-trace-step')!;
    expect(step.getAttribute('data-status')).toBe('error');
    // The failure's first line is the row's detail, because a folded trace of a failed turn must
    // still say what broke.
    expect(step.querySelector('.ark-trace-step-detail')?.textContent).toBe('Error: no such note');
    expect(header(msgEl)).toBe('运行轨迹 · 1 次工具 · 1 次失败');
  });

  it('counts a failure once, not on every refill', () => {
    const { panel } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addToolCall(call);
    const failed = { ...call, result: { ok: false, result: 'boom' } };
    panel.setToolResult(failed);
    panel.setToolResult(failed);

    expect(header(msgEl)).toBe('运行轨迹 · 1 次工具 · 1 次失败');
  });

  it('shows an unknown result as its own state, not as a failure', () => {
    // The call was made and nobody knows whether it took effect. Painting it as an error would
    // tell the user a write was refused when it may have happened - the opposite mistake to the
    // one the server avoids by refusing to replay it.
    const { panel } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addToolCall(call);
    panel.setToolResult({
      ...call,
      result: {
        ok: false,
        state: 'indeterminate',
        result: '工具 write 调用超时（结果未知）：先 read 核对真实文件。',
      },
    });

    const step = msgEl.querySelector('.ark-trace-step')!;
    expect(step.getAttribute('data-status')).toBe('indeterminate');
    expect(step.querySelector('.ark-trace-step-detail')?.textContent).toContain('结果未知');
    // It is not counted as a failure: nothing proved that it failed.
    expect(header(msgEl)).toBe('运行轨迹 · 1 次工具');
  });

  it('reveals arguments and result only when the step is opened', () => {
    const { panel, toggleToolCall } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addToolCall(call);
    panel.setToolResult({ ...call, result: { ok: true, result: '3 notes' } });

    expect(msgEl.querySelector('.ark-trace-step-result')).toBeNull();

    toggleToolCall.mockReturnValue({ ...call, expanded: true, result: { ok: true, result: '3 notes' } });
    (msgEl.querySelector('.ark-trace-step-head') as HTMLElement).click();

    expect(toggleToolCall).toHaveBeenCalledWith('c1');
    const step = msgEl.querySelector('.ark-trace-step')!;
    // The expanded view runs the arguments through the same normalizer as the collapsed
    // header: the wire shape is a parsed object, and the old raw-JSON dump showed live
    // users "[object Object]".
    expect(step.querySelector('.ark-trace-step-args')?.textContent).toBe('query=三体');
    expect(step.querySelector('.ark-trace-step-result')?.textContent).toBe('3 notes');
  });

  it('folds itself when the turn ends cleanly, and stays open when it did not', () => {
    const clean = makePanel();
    const cleanMsg = clean.panel.appendMessage(assistant(''), { animate: true, live: true })!;
    clean.panel.addToolCall(call);
    clean.panel.addToolCall({ ...call, call_id: 'c2' });
    clean.panel.setStep(4);
    expect(cleanMsg.querySelector('.ark-trace')!.classList.contains('ark-trace-open')).toBe(true);
    expect(header(cleanMsg)).toBe('运行轨迹 · 4 步 · 2 次工具');

    clean.panel.finishTurn();
    expect(cleanMsg.querySelector('.ark-trace')!.classList.contains('ark-trace-open')).toBe(false);
    expect(cleanMsg.querySelector('.ark-trace-toggle')?.textContent).toBe('▸');

    const broken = makePanel();
    const brokenMsg = broken.panel.appendMessage(assistant(''), { animate: true, live: true })!;
    broken.panel.addToolCall(call);
    broken.panel.setToolResult({ ...call, result: { ok: false, result: 'boom' } });
    broken.panel.finishTurn();
    expect(brokenMsg.querySelector('.ark-trace')!.classList.contains('ark-trace-open')).toBe(true);
  });

  it('shows what the turn has cost while it is still running', () => {
    const { panel } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addToolCall(call);

    panel.setStep(1, { durationMs: 1400, inputTokens: 5912, outputTokens: 212 });
    expect(header(msgEl)).toBe('运行轨迹 · 1 步 · 1 次工具 · 1.4s · 5.9k/212 tok');

    panel.setStep(2, { durationMs: 3800, inputTokens: 6148, outputTokens: 64 });
    expect(header(msgEl)).toBe('运行轨迹 · 2 步 · 1 次工具 · 5.2s · 12.1k/276 tok');

    // The turn's own totals win over the sum of the steps.
    panel.setTurnTotals(23304, 426);
    expect(header(msgEl)).toBe('运行轨迹 · 2 步 · 1 次工具 · 5.2s · 23.3k/426 tok');
  });

  it('opens and closes on a click of its header', () => {    const { panel } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addToolCall(call);

    const trace = msgEl.querySelector<HTMLElement>('.ark-trace')!;
    const toggle = msgEl.querySelector<HTMLElement>('.ark-trace-header')!;
    toggle.click();
    expect(trace.classList.contains('ark-trace-open')).toBe(false);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    toggle.click();
    expect(trace.classList.contains('ark-trace-open')).toBe(true);
  });

  it('restores a trace folded for a turn that was already on screen', () => {
    const { root, panel } = makePanel();
    const restored = assistant('answer', [
      { ...call, result: { ok: true, result: '3 notes' } },
      { ...call, call_id: 'c2', tool: 'mcp__ark-core__read' },
    ]);
    panel.appendMessage(restored, { animate: false });

    const trace = root.querySelector('.ark-trace')!;
    expect(trace.classList.contains('ark-trace-open')).toBe(false);
    expect(trace.querySelectorAll('.ark-trace-step')).toHaveLength(2);
    expect(trace.querySelector('.ark-trace-summary')?.textContent).toBe('运行轨迹 · 2 次工具');
  });

  it('ignores a result for an unknown call', () => {
    const { panel } = makePanel();
    panel.appendMessage(assistant(''), { animate: true, live: true });
    expect(() => panel.setToolResult({ ...call, call_id: 'nope' })).not.toThrow();
  });
});

describe('reference chips', () => {
  const refs: NoteReference[] = [
    { path: 'notes/a.md', title: 'A', section: 'notes/a.md > ## 背景' },
    { path: 'notes/b.md' },
  ];

  it('renders the chips above the body, dedupes by path and opens the note on click', () => {
    const { root, panel, openNote } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addReferences([refs[0], refs[0]]);
    panel.addReferences([refs[1]]);

    const strip = msgEl.querySelector('.ark-references')!;
    const chips = strip.querySelectorAll('button');
    expect(chips).toHaveLength(2);
    // Above the body, inside the same bubble: nothing else on screen moved.
    expect(strip.nextElementSibling?.classList.contains('ark-message-content')).toBe(true);
    expect(root.children).toHaveLength(1);
    expect(chips[0]!.textContent).toBe('A');
    expect(chips[0]!.getAttribute('title')).toBe('notes/a.md · notes/a.md > ## 背景');
    expect(chips[1]!.textContent).toBe('notes/b.md');
    chips[1]!.click();
    expect(openNote).toHaveBeenCalledWith('notes/b.md');
  });

  it('survives the turn ending: the markdown render touches only the body', () => {
    const { panel, renderMarkdown } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addReferences(refs);
    panel.appendDelta('结论。');
    panel.finishTurn();

    expect(renderMarkdown).toHaveBeenCalled();
    expect(msgEl.querySelectorAll('.ark-reference-chip')).toHaveLength(2);
  });

  it('keeps appending tokens into the same text node while chips arrive between them', () => {
    const { root, panel } = makePanel();
    panel.appendMessage(assistant(''), { animate: true, live: true });
    panel.appendDelta('hi ');
    const before = countNodes(root);

    panel.addReferences(refs);
    panel.appendDelta('world');

    expect(panel.liveText).toBe('hi world');
    expect(countNodes(root)).toBe(before + 3); // the strip and two chips, nothing else
  });

  it('redraws the chips of a rebuilt bubble and still dedupes', () => {
    const { panel, openNote } = makePanel();
    const msgEl = panel.appendMessage(assistant('答案', [], refs), { animate: false })!;

    expect(msgEl.querySelectorAll('.ark-reference-chip')).toHaveLength(2);
    panel.addReferences(refs);
    expect(msgEl.querySelectorAll('.ark-reference-chip')).toHaveLength(2);
    (msgEl.querySelector('.ark-reference-chip') as HTMLElement).click();
    expect(openNote).toHaveBeenCalledWith('notes/a.md');
  });
});

describe('mount / finishTurn', () => {
  it('keeps the seen count across a rebuild so old bubbles do not fade again', () => {
    const { root, panel } = makePanel();
    panel.appendMessage({ role: 'user', content: 'one' }, { animate: true });
    panel.appendMessage(assistant('two'), { animate: true });

    expect(panel.seen).toBe(2);

    // What chatView does: capture the count, then rebuild the list.
    const seen = panel.seen;
    const rebuilt = doc.createElement('div');
    doc.body.appendChild(rebuilt);
    panel.mount(rebuilt);
    panel.appendMessage({ role: 'user', content: 'one' }, { animate: shouldAnimate(0, seen) });
    panel.appendMessage(assistant('two'), { animate: shouldAnimate(1, seen) });

    expect(rebuilt.children).toHaveLength(2);
    for (const child of Array.from(rebuilt.children)) {
      expect(child.classList.contains(NEW_MESSAGE_CLASS)).toBe(false);
    }
    expect(root.children).toHaveLength(2);
  });

  it('does not shrink the seen count while a rebuild is in progress', () => {
    const { panel } = makePanel();
    panel.appendMessage({ role: 'user', content: 'one' }, { animate: true });
    panel.appendMessage({ role: 'user', content: 'two' }, { animate: true });

    const rebuilt = doc.createElement('div');
    doc.body.appendChild(rebuilt);
    panel.mount(rebuilt);
    panel.appendMessage({ role: 'user', content: 'one' }, { animate: false });

    // Halfway through the rebuild the count still reflects what the user has seen.
    expect(panel.seen).toBe(2);
  });

  it('reset makes a fresh conversation animate again', () => {
    const { panel } = makePanel();
    panel.appendMessage({ role: 'user', content: 'one' }, { animate: true });
    expect(shouldAnimate(0, panel.seen)).toBe(false);

    panel.reset();

    expect(panel.seen).toBe(0);
    expect(shouldAnimate(0, panel.seen)).toBe(true);
  });

  it('finishTurn clears the append target and reports whether there was text', () => {
    const { panel, renderMarkdown } = makePanel();
    panel.appendMessage(assistant(''), { animate: true, live: true });
    expect(panel.finishTurn()).toBe(false);
    expect(panel.hasLiveBubble).toBe(false);
    expect(renderMarkdown).not.toHaveBeenCalled();

    panel.appendMessage(assistant(''), { animate: true, live: true });
    panel.appendDelta('hi');
    expect(panel.finishTurn()).toBe(true);
    expect(panel.hasLiveBubble).toBe(false);
    expect(panel.liveText).toBeNull();
  });

  it('drops deltas that arrive after the turn closed', () => {
    const { panel } = makePanel();
    panel.appendMessage(assistant(''), { animate: true, live: true });
    panel.finishTurn();
    expect(() => panel.appendDelta('late')).not.toThrow();
  });
});

describe('turn feedback bar', () => {
  function assistantWithTurn(content: string, turnId?: string): AssistantMessage {
    return turnId === undefined
      ? assistant(content)
      : { role: 'assistant', content, toolCalls: [], turnId };
  }

  it('renders the rating bar for a finished bubble that carries a turn id', () => {
    const { root, panel, renderTurnFeedback } = makePanel();
    panel.appendMessage(assistantWithTurn('回答', 'turn-1'), { animate: false });

    expect(renderTurnFeedback).toHaveBeenCalledTimes(1);
    const [container, turnId] = renderTurnFeedback.mock.calls[0]!;
    expect(turnId).toBe('turn-1');
    expect((container as HTMLElement).className).toBe('ark-turn-feedback-slot');
    expect(root.querySelector('.ark-turn-feedback-slot')).not.toBeNull();
  });

  it('renders no rating bar while the turn id is unknown', () => {
    const { panel, renderTurnFeedback } = makePanel();
    panel.appendMessage(assistant('回答'), { animate: false });
    expect(renderTurnFeedback).not.toHaveBeenCalled();
  });

  it('does not rate a bubble that is still streaming', () => {
    const { panel, renderTurnFeedback } = makePanel();
    panel.appendMessage(assistantWithTurn('', 'turn-1'), { animate: true, live: true });
    panel.appendDelta('正在写');
    expect(renderTurnFeedback).not.toHaveBeenCalled();
  });

  it('attaches the bar once the live turn finishes, and never twice', () => {
    const { panel, renderTurnFeedback } = makePanel();
    panel.appendMessage(assistantWithTurn('', 'turn-1'), { animate: true, live: true });
    panel.appendDelta('回答完');
    panel.finishTurn();

    panel.attachFeedback('turn-1');
    panel.attachFeedback('turn-1');

    expect(renderTurnFeedback).toHaveBeenCalledTimes(1);
    expect(renderTurnFeedback.mock.calls[0]![1]).toBe('turn-1');
  });

  it('keeps one bar per turn across different turns', () => {
    const { panel, renderTurnFeedback } = makePanel();
    panel.appendMessage(assistantWithTurn('第一条', 'turn-1'), { animate: false });
    panel.appendMessage({ role: 'user', content: '下一个问题' }, { animate: false });
    panel.appendMessage(assistantWithTurn('第二条', 'turn-2'), { animate: false });

    expect(renderTurnFeedback).toHaveBeenCalledTimes(2);
    expect(renderTurnFeedback.mock.calls.map((call) => call[1])).toEqual(['turn-1', 'turn-2']);
  });

  it('attaches nothing when there is no message on screen', () => {
    const { panel, renderTurnFeedback } = makePanel();
    panel.attachFeedback('turn-1');
    expect(renderTurnFeedback).not.toHaveBeenCalled();
  });
});

describe('reference chip cap', () => {
  it('shows the cap, collapses the rest behind +N, and expands on click', () => {
    const { panel, openNote } = makePanel();
    panel.appendMessage(assistant(''), { animate: true, live: true })!;
    const many: NoteReference[] = Array.from({ length: 12 }, (_, i) => ({ path: `notes/n${i}.md`, title: `N${i}` }));
    panel.addReferences(many);
    const strip = doc.querySelector('.ark-references')!;
    let chips = strip.querySelectorAll('button');
    expect(chips).toHaveLength(9); // 8 notes + the expander
    expect(chips[7]!.textContent).toBe('N7');
    expect(chips[8]!.textContent).toBe('+4 更多');
    (chips[8] as HTMLElement).click();
    chips = strip.querySelectorAll('button');
    expect(chips).toHaveLength(12);
    (chips[11] as HTMLElement).click();
    expect(openNote).toHaveBeenCalledWith('notes/n11.md');
  });

  it('keeps counting across batches: a second batch past the cap joins the expander', () => {
    const { panel } = makePanel();
    panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addReferences(Array.from({ length: 8 }, (_, i) => ({ path: `notes/a${i}.md` })));
    panel.addReferences(Array.from({ length: 3 }, (_, i) => ({ path: `notes/b${i}.md` })));
    const strip = doc.querySelector('.ark-references')!;
    const chips = strip.querySelectorAll('button');
    expect(chips).toHaveLength(9); // 8 notes + one expander
    expect(chips[8]!.textContent).toBe('+3 更多');
  });
});

describe('the failover trace notice', () => {
  const notice = {
    failedModel: 'primary-model',
    nextModel: 'backup-model',
    category: 'upstream',
    detail: '上游 503',
  };

  it('appends one quiet line to the running turn’s trace, styled as trace text, not an alert', () => {
    const { panel } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addFailover(notice);

    const line = msgEl.querySelector('.ark-trace-failover')!;
    expect(msgEl.querySelectorAll('.ark-trace')).toHaveLength(1);
    expect(line.textContent).toBe(
      '容灾切换 · 原模型 primary-model → 备选 backup-model · 原因 上游 503 · 类别 upstream',
    );
    // A trace line among the steps, not a new card or alert box anywhere in the bubble.
    expect(msgEl.querySelector('.ark-error')).toBeNull();
    expect(line.className).toBe('ark-trace-failover');
  });

  it('creates the trace when the turn has none yet — a switch can be the first thing that happens', () => {
    const { panel } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addFailover(notice);

    expect(msgEl.querySelector('.ark-trace')!.classList.contains('ark-trace-open')).toBe(true);
    expect(msgEl.querySelectorAll('.ark-trace-failover')).toHaveLength(1);
  });

  it('stacks one line per switch and does not touch the trace header’s counts', () => {
    const { panel } = makePanel();
    const msgEl = panel.appendMessage(assistant(''), { animate: true, live: true })!;
    panel.addFailover(notice);
    panel.addFailover({ ...notice, failedModel: 'backup-model', nextModel: null, category: 'auth' });

    const lines = msgEl.querySelectorAll('.ark-trace-failover');
    expect(lines).toHaveLength(2);
    expect(lines[1]!.textContent).toBe('容灾切换 · 原模型 backup-model · 原因 上游 503 · 类别 auth');
    // The summary counts work done, not switches; a failover is neither a tool nor a failure.
    expect(msgEl.querySelector('.ark-trace-summary')?.textContent).toBe('运行轨迹');
  });

  it('does nothing when there is no bubble to hang the trace on', () => {
    const { panel } = makePanel();
    expect(() => panel.addFailover(notice)).not.toThrow();
    expect(doc.querySelector('.ark-trace-failover')).toBeNull();
  });
});
