/**
 * The message list of the chat panel, and the only place that mutates it during a turn.
 *
 * Written without importing `obsidian` on purpose: the guarantee this file exists to provide —
 * that a streaming reply never tears down and rebuilds the panel — is exactly the guarantee that
 * was missing, and it can only be checked against a real DOM in a test.
 *
 * The rules, in one place:
 *  - A message element is created once, and never recreated while it is on screen.
 *  - A token is appended to a text node inside the streaming bubble; it does not go through the
 *    message list at all.
 *  - A turn's tool calls live in one folded trace, appended when the first call appears and filled
 *    in place when each finishes.
 *  - Only a message that is genuinely new gets the entry animation.
 */

import type { ChatMessage, NoteReference } from './chatClient';
import type { AssistantMessage, FailoverNotice, ToolCall, ToolResult, TurnCost } from './chatModel';
import {
  failoverNoticeText,
  formatDuration,
  splitTool,
  summariseArguments,
  toolLabel,
  traceSummary,
  type TraceTotals,
} from './traceText';

export type PanelMessage = ChatMessage | AssistantMessage;

export interface ChatPanelDeps {
  /** Render markdown into `container`; must not clear the container's parent. */
  renderMarkdown(container: HTMLElement, markdown: string): void;
  /** Turn vault paths inside a rendered block into links. */
  linkify(container: HTMLElement): void;
  /** Flip the expanded flag of a tool call and return the updated call. */
  toggleToolCall(callId: string): ToolCall | undefined;
  /** Open a vault note; a reference chip is a shortcut to the source. */
  openNote(path: string): void;
  /** Draw the turn-rating bar into `container` for the turn with this id. */
  renderTurnFeedback(container: HTMLElement, turnId: string): void;
}

/** Class that opts a message into the entry animation. */
export const NEW_MESSAGE_CLASS = 'ark-message-enter';

/** Chips one strip shows before it collapses the rest behind a "+N 更多" expander. */
export const MAX_VISIBLE_REFERENCE_CHIPS = 8;

export function isAssistantMessage(message: PanelMessage): message is AssistantMessage {
  return message.role === 'assistant' && 'toolCalls' in message;
}

/**
 * Whether the message at `index` should animate in.
 *
 * The panel can be rebuilt (a tab switch recreates every bubble), so animating everything would
 * replay the fade on replies that were already on screen — which is precisely what made the view
 * flash. Only messages past what the user has already seen are new.
 */
export function shouldAnimate(index: number, drawnBefore: number): boolean {
  return index >= drawnBefore;
}

/** One turn's trace: the header that summarises it and the list of steps. */
interface Trace {
  root: HTMLElement;
  summary: HTMLElement;
  toggle: HTMLElement;
  body: HTMLElement;
  /** Tool calls in this trace, so the header can count them. */
  total: number;
  failures: number;
  /** Model steps this turn has taken; 0 until the first snapshot arrives. */
  steps: number;
  /** Wall time the model calls have taken so far, summed from the snapshots. */
  durationMs: number;
  /** Tokens the turn has spent so far. */
  inputTokens: number;
  outputTokens: number;
}

export class ChatPanel {
  private root: HTMLElement | null = null;
  /** One element per entry of the chat state's message list. */
  private msgEls: HTMLElement[] = [];
  private liveMsgEl: HTMLElement | null = null;
  private liveContentEl: HTMLElement | null = null;
  private liveTextNode: Text | null = null;
  /** The trace of the turn that is running, if it has produced any tool call. */
  private liveTrace: Trace | null = null;
  /** Latest step number reported for this turn, kept before the trace exists. */
  private lastStep = 0;
  /** Totals reported so far, also kept before the trace exists. */
  private turnDurationMs = 0;
  private turnInputTokens = 0;
  private turnOutputTokens = 0;
  /**
   * The cost of the turn that just finished, kept for exactly one read: `finishTurn()` freezes it
   * and the view copies it onto the assistant message before resetting the live counters, so a
   * later repaint can redraw the same "步 · 工具 · 耗时 · token" line.
   */
  lastFinishedCost: TurnCost | null = null;
  private readonly stepEls = new Map<string, HTMLElement>();  private readonly calls = new Map<string, ToolCall>();
  /** The current turn's reference strip, and the bubble it belongs to. */
  private refStripEl: HTMLElement | null = null;
  private refStripMsgEl: HTMLElement | null = null;
  private readonly refPaths = new Set<string>();
  /** Turn ids whose rating bar is already on screen, so a turn never gets two. */
  private readonly feedbackTurns = new Set<string>();
  /**
   * How many messages have been shown to the user. Deliberately survives `reset`, so a rebuild
   * still knows which messages are old.
   */
  private drawnCount = 0;

  constructor(private readonly deps: ChatPanelDeps) {}

  /** Attach to a freshly created (empty) message list. */
  mount(root: HTMLElement): void {
    this.root = root;
    this.msgEls = [];
    this.liveMsgEl = null;
    this.liveContentEl = null;
    this.liveTextNode = null;
    this.liveTrace = null;
    this.lastStep = 0;
    this.turnDurationMs = 0;
    this.turnInputTokens = 0;
    this.turnOutputTokens = 0;
    this.stepEls.clear();
    this.calls.clear();
    this.refStripEl = null;
    this.refStripMsgEl = null;
    this.refPaths.clear();
    this.feedbackTurns.clear();
  }

  /** How many messages the user has already seen. */
  get seen(): number {
    return this.drawnCount;
  }

  /**
   * Forget what has been shown, for a conversation that starts over.
   *
   * Deliberately *not* part of `mount`: a rebuild after a tab switch must keep counting, or every
   * message would replay its entry animation.
   */
  reset(): void {
    this.drawnCount = 0;
  }

  /** True while a turn has a bubble that text can be appended to. */
  get hasLiveBubble(): boolean {
    return this.liveTextNode !== null;
  }

  /** The text of the streaming bubble, for the final markdown render. */
  get liveText(): string | null {
    return this.liveTextNode?.data ?? null;
  }

  /**
   * Append one message. `live` keeps the content as plain text and makes it the append target, so
   * incoming tokens extend this element instead of causing a redraw.
   */
  appendMessage(message: PanelMessage, options: { animate: boolean; live?: boolean }): HTMLElement | null {
    const root = this.root;
    if (root === null) return null;

    const classes = ['ark-message', `ark-message-${message.role}`];
    if (options.animate) classes.push(NEW_MESSAGE_CLASS);
    const msgEl = root.ownerDocument.createElement('div');
    msgEl.className = classes.join(' ');
    // No role label: the layout already says who is speaking, and the label was 10px of
    // typographic noise above every message.

    const contentEl = root.ownerDocument.createElement('div');
    contentEl.className = 'ark-message-content';
    msgEl.appendChild(contentEl);

    if (isAssistantMessage(message)) {
      if (options.live === true) {
        this.bindLive(msgEl, contentEl, message.content);
      } else {
        this.deps.renderMarkdown(contentEl, message.content);
      }
      // A rebuilt bubble (tab switch, an approval round trip) redraws the chips it had.
      if (message.references !== undefined && message.references.length > 0) {
        this.addReferencesTo(this.ensureReferenceStrip(msgEl), message.references);
      }
      if (message.toolCalls.length > 0) {
        const trace = this.buildTrace(false);
        msgEl.appendChild(trace.root);
        for (const call of message.toolCalls) this.appendStep(trace, call);
        if (options.live === true) this.liveTrace = trace;
        this.refreshTraceHeader(trace);
      }
      // A finished turn the panel already knows the id of (a restored conversation, or a
      // rebuilt view) gets its rating bar right away; the turn that just streamed gets it
      // from `attachFeedback` once `finishTurn` has closed it.
      if (options.live !== true && message.turnId) {
        this.attachFeedbackTo(msgEl, message.turnId);
      }
    } else if (message.role === 'user') {
      contentEl.textContent = message.content;
      // Prompts mention note paths; keep them clickable like assistant prose.
      this.deps.linkify(contentEl);
    } else {
      this.deps.renderMarkdown(contentEl, message.content);
    }

    root.appendChild(msgEl);
    this.msgEls.push(msgEl);
    // Monotonic on purpose: `mount` empties `msgEls` for a rebuild, and the seen count must not
    // shrink halfway through it.
    this.drawnCount = Math.max(this.drawnCount, this.msgEls.length);
    return msgEl;
  }

  /**
   * Make sure the turn's assistant bubble exists and is the append target.
   *
   * Needed for the first token of a turn (no bubble is on screen yet) and after an approval round
   * trip, which starts a fresh turn on a message that is already drawn.
   */
  ensureLiveBubble(index: number, message: AssistantMessage): void {
    const root = this.root;
    if (root === null) return;

    if (this.msgEls.length <= index) {
      this.appendMessage(message, { animate: true, live: true });
      return;
    }

    const msgEl = this.msgEls[index];
    if (msgEl === this.liveMsgEl && this.liveTextNode !== null) return;
    const contentEl = msgEl.querySelector<HTMLElement>('.ark-message-content');
    if (contentEl === null) return;
    this.bindLive(msgEl, contentEl, message.content);
  }

  /**
   * Append one streamed token.
   *
   * The hot path: it mutates a single text node. Nothing is re-created, so nothing on screen can
   * blink, the scroll position is untouched and the entry animation cannot replay.
   */
  appendDelta(delta: string): void {
    this.liveTextNode?.appendData(delta);
  }

  /**
   * Add this turn's note references as clickable chips above the streaming bubble's body.
   *
   * Events may arrive before the first token (no bubble yet) or between tokens; both land on
   * the same strip, and a path already shown is dropped, never drawn twice. The strip is one
   * element per turn: adding a chip touches nothing else in the panel.
   */
  addReferences(references: NoteReference[]): void {
    const msgEl = this.liveMsgEl ?? this.msgEls[this.msgEls.length - 1];
    if (msgEl === undefined) return;
    this.addReferencesTo(this.ensureReferenceStrip(msgEl), references);
  }

  /** The strip for one turn's chips, created above the bubble's body on first use. */
  private ensureReferenceStrip(msgEl: HTMLElement): HTMLElement | null {
    if (this.refStripEl !== null && this.refStripMsgEl === msgEl) return this.refStripEl;
    const contentEl = msgEl.querySelector<HTMLElement>('.ark-message-content');
    if (contentEl === null) return null;
    const strip = msgEl.ownerDocument.createElement('div');
    strip.className = 'ark-references';
    msgEl.insertBefore(strip, contentEl);
    this.refStripEl = strip;
    this.refStripMsgEl = msgEl;
    this.refPaths.clear();
    return strip;
  }

  /**
   * Append one chip per unseen path; the label prefers the title, the tooltip the breadcrumb.
   * A broad search can name dozens of notes, and a wall of chips is its own noise, so past
   * the cap the strip shows one "+N 更多" chip that expands the rest in place. Counts live
   * on the strip element: a turn's references can arrive in several batches.
   */
  private addReferencesTo(strip: HTMLElement | null, references: NoteReference[]): void {
    if (strip === null) return;
    let shown = Number(strip.dataset.arkChipCount ?? '0');
    let hidden = Number(strip.dataset.arkChipHidden ?? '0');
    let moreChip = strip.querySelector<HTMLElement>('.ark-reference-chip--more');
    const newlyHidden: NoteReference[] = [];
    for (const ref of references) {
      if (!ref || typeof ref.path !== 'string' || ref.path === '' || this.refPaths.has(ref.path)) continue;
      this.refPaths.add(ref.path);
      if (shown < MAX_VISIBLE_REFERENCE_CHIPS) {
        this.appendReferenceChip(strip, ref);
        shown += 1;
        continue;
      }
      newlyHidden.push(ref);
      if (moreChip === null) {
        moreChip = strip.ownerDocument.createElement('button');
        moreChip.className = 'ark-reference-chip ark-reference-chip--more';
        moreChip.setAttribute('type', 'button');
        strip.appendChild(moreChip);
      }
    }
    if (moreChip !== null && newlyHidden.length > 0) {
      hidden += newlyHidden.length;
      moreChip.textContent = `+${hidden} 更多`;
      const rest = newlyHidden;
      moreChip.addEventListener('click', () => {
        for (const ref of rest) this.appendReferenceChip(strip, ref);
        moreChip?.remove();
        strip.dataset.arkChipHidden = '0';
      });
      strip.dataset.arkChipHidden = String(hidden);
    }
    strip.dataset.arkChipCount = String(shown);
  }

  /** One clickable chip: the label prefers the title, the tooltip the breadcrumb. */
  private appendReferenceChip(strip: HTMLElement, ref: NoteReference): void {
    const chip = strip.ownerDocument.createElement('button');
    chip.className = 'ark-reference-chip';
    chip.setAttribute('type', 'button');
    chip.setAttribute('aria-label', `打开参考笔记 ${ref.path}`);
    chip.textContent = typeof ref.title === 'string' && ref.title !== '' ? ref.title : ref.path;
    const section = typeof ref.section === 'string' && ref.section !== '' ? ref.section : null;
    chip.setAttribute('title', section === null ? ref.path : `${ref.path} · ${section}`);
    chip.addEventListener('click', () => this.deps.openNote(ref.path));
    const more = strip.querySelector<HTMLElement>('.ark-reference-chip--more');
    if (more === null) strip.appendChild(chip);
    else strip.insertBefore(chip, more);
  }

  /** How many model steps the running turn has taken, and what it has spent so far. */
  setStep(step: number, totals: TraceTotals = {}): void {
    // Remembered even before a trace exists: a turn often starts with a snapshot and its first
    // tool call, in that order, and the header must not start at zero.
    this.lastStep = Math.max(this.lastStep, step);
    this.addTotals(totals);
  }

  /** Record what the turn spent, so the header can say "5.2s · 23.3k/426" while it runs. */
  addTotals(totals: TraceTotals): void {
    this.turnDurationMs += totals.durationMs ?? 0;
    this.turnInputTokens += totals.inputTokens ?? 0;
    this.turnOutputTokens += totals.outputTokens ?? 0;
    const trace = this.liveTrace;
    if (trace === null) return;
    this.syncTotals(trace);
    this.refreshTraceHeader(trace);
  }

  /** Overwrite the token counts with the turn's own totals, which are authoritative. */
  setTurnTotals(inputTokens: number, outputTokens: number): void {
    this.turnInputTokens = inputTokens;
    this.turnOutputTokens = outputTokens;
    const trace = this.liveTrace;
    if (trace === null) return;
    this.syncTotals(trace);
    this.refreshTraceHeader(trace);
  }

  /** Append a tool call to the turn's trace. */
  addToolCall(call: ToolCall): void {
    const trace = this.liveTrace ?? this.ensureLiveTrace();
    if (trace === null) return;
    this.appendStep(trace, call);
    this.refreshTraceHeader(trace);
  }

  /**
   * Record one pre-first-delta model switch (`ark.failover`) in the turn's trace.
   *
   * One quiet line among the steps — never an alert and never a header count: the switch
   * succeeded and the turn goes on. The trace is created on first use, because a switch can
   * be the very first thing a turn produces.
   */
  addFailover(notice: FailoverNotice): void {
    const trace = this.liveTrace ?? this.ensureLiveTrace();
    if (trace === null) return;
    const line = this.doc.createElement('div');
    line.className = 'ark-trace-failover';
    line.textContent = failoverNoticeText(notice);
    trace.body.appendChild(line);
    // Keep the header honest even when the switch is the trace's first content.
    this.refreshTraceHeader(trace);
  }

  /** Fill in the result of a tool call that is already on screen. */
  setToolResult(call: ToolCall): void {
    const stepEl = this.stepEls.get(call.call_id);
    if (stepEl === undefined) return;
    const wasFailure = (() => {
      const previous = this.calls.get(call.call_id)?.result;
      return previous !== undefined && !previous.ok && previous.state !== 'indeterminate';
    })();
    this.fillStep(stepEl, call);
    const trace = this.liveTrace;
    if (trace === null) return;
    const isFailure = call.result !== undefined && !call.result.ok
      && call.result.state !== 'indeterminate';
    if (isFailure && !wasFailure) trace.failures += 1;
    this.refreshTraceHeader(trace);
  }

  /**
   * Close out the turn: turn the streamed plain text into markdown, in the same bubble.
   *
   * Returns true when there was streamed text to render.
   */
  finishTurn(): boolean {
    const contentEl = this.liveContentEl;
    const text = this.liveTextNode?.data ?? null;
    const trace = this.liveTrace;
    // Freeze the cost before the counters below are reset: this is the only moment the turn's
    // totals still exist, and the transcript needs them to survive a repaint.
    this.lastFinishedCost = {
      steps: this.lastStep,
      toolCalls: this.calls.size,
      durationMs: this.turnDurationMs,
      inputTokens: this.turnInputTokens,
      outputTokens: this.turnOutputTokens,
    };
    this.liveMsgEl = null;
    this.liveContentEl = null;
    this.liveTextNode = null;
    this.liveTrace = null;
    this.lastStep = 0;
    this.turnDurationMs = 0;
    this.turnInputTokens = 0;
    this.turnOutputTokens = 0;

    if (trace !== null) {
      // Fold the trace once the turn is over — unless something failed, which is exactly the
      // moment the user wants to see what happened.
      if (trace.failures === 0) this.setTraceOpen(trace, false);
      this.refreshTraceHeader(trace);
    }

    if (contentEl === null || text === null || text === '') return false;
    // Same element, same position in the list: only its content changes, so nothing can flash.
    this.deps.renderMarkdown(contentEl, text);
    return true;
  }

  /**
   * Redraw a finished turn's cost line under its bubble.
   *
   * The same `traceSummary` the live trace header uses, so a restored line reads exactly like the
   * one the user watched while the turn ran. Called by the replay after a repaint; a turn with no
   * step yet gets nothing (there is no cost to report).
   */
  renderTurnCost(index: number, cost: TurnCost): void {
    if (cost.steps <= 0) return;
    const msgEl = this.msgEls[index];
    if (msgEl === undefined) return;
    const existing = msgEl.querySelector<HTMLElement>('.ark-turn-cost');
    const line =
      existing ??
      (() => {
        const el = msgEl.ownerDocument.createElement('div');
        el.className = 'ark-turn-cost';
        msgEl.appendChild(el);
        return el;
      })();
    line.textContent = traceSummary(cost.steps, cost.toolCalls, 0, {
      durationMs: cost.durationMs,
      inputTokens: cost.inputTokens,
      outputTokens: cost.outputTokens,
    });
  }

  /**
   * Draw the rating bar for a finished turn under the bubble that is on screen last.
   *
   * Called when the turn's stream has closed and the state knows the reply's `turnId`.
   * A turn gets one bar no matter how often it is asked for.
   */
  attachFeedback(turnId: string): void {
    const msgEl = this.msgEls[this.msgEls.length - 1];
    if (msgEl === undefined) return;
    this.attachFeedbackTo(msgEl, turnId);
  }

  /**
   * The slot for a finished turn's own actions (`查看双栏 Diff`, `撤销本轮`), or null.
   *
   * One slot per bubble, found by class rather than by position: the caller re-attaches after a
   * rebuild, and a second slot would stack two identical button rows. It sits beside the rating
   * slot and below the content, so nothing above it moves when it appears.
   */
  attachTurnActions(index: number): HTMLElement | null {
    const msgEl = this.msgEls[index];
    if (msgEl === undefined) return null;
    const existing = msgEl.querySelector<HTMLElement>('.ark-turn-actions');
    if (existing !== null) return existing;
    const slot = msgEl.ownerDocument.createElement('div');
    slot.className = 'ark-turn-actions';
    msgEl.appendChild(slot);
    return slot;
  }

  private attachFeedbackTo(msgEl: HTMLElement, turnId: string): void {
    if (!turnId || this.feedbackTurns.has(turnId)) return;
    // The bar lives in its own slot below the content; the dep renders into it, and the
    // class check keeps a rebuild from stacking a second bar on an already-rated bubble.
    if (msgEl.querySelector('.ark-turn-feedback')) {
      this.feedbackTurns.add(turnId);
      return;
    }
    const slot = this.doc.createElement('div');
    slot.className = 'ark-turn-feedback-slot';
    msgEl.appendChild(slot);
    this.deps.renderTurnFeedback(slot, turnId);
    this.feedbackTurns.add(turnId);
  }

  /** Point the token appender at a bubble's content element. */
  private bindLive(msgEl: HTMLElement, contentEl: HTMLElement, text: string): void {
    const node = msgEl.ownerDocument.createTextNode(text);
    // `replaceChildren` is standard DOM; Obsidian's `empty()` is an app-added helper that does not
    // exist on elements created outside it.
    contentEl.replaceChildren(node);
    this.liveMsgEl = msgEl;
    this.liveContentEl = contentEl;
    this.liveTextNode = node;
  }

  /** Document to create elements with — the panel's own when mounted, else the ambient one. */
  private get doc(): Document {
    const root = this.root;
    return root === null ? document : root.ownerDocument;
  }

  /** Create the running turn's trace on first use, attaching it under the live bubble. */
  private ensureLiveTrace(): Trace | null {
    const msgEl = this.liveMsgEl ?? this.msgEls[this.msgEls.length - 1];
    if (msgEl === undefined) return null;
    const trace = this.buildTrace(true);
    msgEl.appendChild(trace.root);
    this.liveTrace = trace;
    return trace;
  }

  /**
   * The trace of one turn: a header that says how much work happened, and a body of steps.
   *
   * `open` starts true for a turn that is still running (the panel is the only sign that anything
   * is happening) and false for one restored from state.
   */
  private buildTrace(open: boolean): Trace {
    const doc = this.doc;
    const root = doc.createElement('div');
    root.className = 'ark-trace';

    const header = doc.createElement('button');
    header.className = 'ark-trace-header';
    header.setAttribute('type', 'button');
    const summary = doc.createElement('span');
    summary.className = 'ark-trace-summary';
    const toggle = doc.createElement('span');
    toggle.className = 'ark-trace-toggle';
    header.appendChild(summary);
    header.appendChild(toggle);

    const body = doc.createElement('div');
    body.className = 'ark-trace-body';

    root.appendChild(header);
    root.appendChild(body);

    const trace: Trace = {
      root,
      summary,
      toggle,
      body,
      total: 0,
      failures: 0,
      steps: this.lastStep,
      durationMs: this.turnDurationMs,
      inputTokens: this.turnInputTokens,
      outputTokens: this.turnOutputTokens,
    };
    this.setTraceOpen(trace, open);
    header.addEventListener('click', () => {
      this.setTraceOpen(trace, !root.classList.contains('ark-trace-open'));
    });
    return trace;
  }

  private setTraceOpen(trace: Trace, open: boolean): void {
    trace.root.classList.toggle('ark-trace-open', open);
    trace.root.querySelector('.ark-trace-header')?.setAttribute('aria-expanded', String(open));
    trace.toggle.textContent = open ? '▾' : '▸';
  }

  /** Copy the turn's running totals onto one trace. */
  private syncTotals(trace: Trace): void {
    trace.steps = this.lastStep;
    trace.durationMs = this.turnDurationMs;
    trace.inputTokens = this.turnInputTokens;
    trace.outputTokens = this.turnOutputTokens;
  }

  private refreshTraceHeader(trace: Trace): void {
    trace.summary.textContent = traceSummary(trace.steps, trace.total, trace.failures, {
      durationMs: trace.durationMs,
      inputTokens: trace.inputTokens,
      outputTokens: trace.outputTokens,
    });
    trace.root.classList.toggle('ark-trace-failed', trace.failures > 0);
  }

  private appendStep(trace: Trace, call: ToolCall): void {
    const doc = this.doc;
    const stepEl = doc.createElement('div');
    stepEl.className = 'ark-trace-step';
    stepEl.dataset.callId = call.call_id;
    this.fillStep(stepEl, call);
    trace.body.appendChild(stepEl);
    this.stepEls.set(call.call_id, stepEl);
    trace.total += 1;
    if (call.result?.ok === false) trace.failures += 1;
  }

  /** Render one step: a one-line summary, plus the raw arguments and result when expanded. */
  private fillStep(stepEl: HTMLElement, call: ToolCall): void {
    const doc = stepEl.ownerDocument;
    const { server } = splitTool(call.tool);
    const args = summariseArguments(call.arguments);
    const result = call.result;
    // An unknown result is not a failure: the call was made and nobody knows whether it took
    // effect. Painting it as an error would tell the user a write was refused when it may have
    // happened, so it gets its own state and its own wording.
    const status = result === undefined ? 'running' : stepStatus(result);
    this.calls.set(call.call_id, call);

    stepEl.dataset.status = status;
    stepEl.replaceChildren();

    const head = doc.createElement('button');
    head.className = 'ark-trace-step-head';
    head.setAttribute('type', 'button');
    head.setAttribute('aria-expanded', String(call.expanded));

    const label = doc.createElement('span');
    label.className = 'ark-trace-step-label';
    label.textContent = toolLabel(call.tool);
    if (server !== null) label.title = call.tool;

    const detail = doc.createElement('span');
    detail.className = 'ark-trace-step-detail';
    // One line, always: the arguments, or the first line of the outcome, so a failure or an
    // unknown result is visible without expanding anything.
    detail.textContent = status === 'ok' || status === 'running'
      ? args
      : firstLine(result?.result ?? '');

    const duration = doc.createElement('span');
    duration.className = 'ark-trace-step-dur';
    duration.textContent = formatDuration(result?.durationMs);

    head.appendChild(label);
    head.appendChild(detail);
    head.appendChild(duration);
    head.addEventListener('click', () => {
      const updated = this.deps.toggleToolCall(call.call_id);
      if (updated !== undefined) this.fillStep(stepEl, updated);
    });
    stepEl.appendChild(head);
    if (!call.expanded) return;

    const argsEl = doc.createElement('div');
    argsEl.className = 'ark-trace-step-args';
    // The expanded view shows every argument, not the two-entry summary the collapsed
    // header uses; the wire shape is a parsed object, so this goes through the same
    // normalizer instead of assuming a string.
    const argsDetail = summariseArguments(call.arguments, Number.MAX_SAFE_INTEGER, 2000);
    argsEl.textContent = argsDetail === '' ? '（无参数）' : argsDetail;
    stepEl.appendChild(argsEl);

    if (result === undefined) return;
    const resultEl = doc.createElement('div');
    resultEl.className = `ark-trace-step-result ${result.ok ? 'ark-trace-step-result-ok' : 'ark-trace-step-result-error'}`;
    // Tool output is plain text (paths, line numbers, raw note bodies), not markdown.
    resultEl.textContent = result.result === '' ? '（无输出）' : result.result;
    this.deps.linkify(resultEl);
    stepEl.appendChild(resultEl);
  }
}

function firstLine(text: string): string {
  const line = text.trim().split('\n')[0] ?? '';
  return line.length > 80 ? `${line.slice(0, 79)}…` : line;
}

/** How one step ended, with an unknown result kept separate from a proved failure. */
function stepStatus(result: ToolResult): 'ok' | 'error' | 'indeterminate' {
  if (result.state === 'indeterminate') return 'indeterminate';
  return result.ok ? 'ok' : 'error';
}
