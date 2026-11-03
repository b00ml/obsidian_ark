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
 *  - A tool card is appended when it appears and filled in place when it finishes.
 *  - Only a message that is genuinely new gets the entry animation.
 */

import type { ChatMessage } from './chatClient';
import type { AssistantMessage, ToolCall } from './chatModel';

export type PanelMessage = ChatMessage | AssistantMessage;

export interface ChatPanelDeps {
  /** Render markdown into `container`; must not clear the container's parent. */
  renderMarkdown(container: HTMLElement, markdown: string): void;
  /** Turn vault paths inside a rendered block into links. */
  linkify(container: HTMLElement): void;
  /** Flip the expanded flag of a tool card and return the updated call. */
  toggleToolCall(callId: string): ToolCall | undefined;
}

/** Class that opts a message into the entry animation. */
export const NEW_MESSAGE_CLASS = 'ark-message-enter';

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

export class ChatPanel {
  private root: HTMLElement | null = null;
  /** One element per entry of the chat state's message list. */
  private msgEls: HTMLElement[] = [];
  private liveMsgEl: HTMLElement | null = null;
  private liveContentEl: HTMLElement | null = null;
  private liveTextNode: Text | null = null;
  private readonly toolCardEls = new Map<string, HTMLElement>();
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
    this.toolCardEls.clear();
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

    const roleEl = root.ownerDocument.createElement('div');
    roleEl.className = 'ark-message-role';
    roleEl.textContent = message.role === 'user' ? '用户' : message.role === 'assistant' ? '助手' : message.role.toUpperCase();
    msgEl.appendChild(roleEl);

    const contentEl = root.ownerDocument.createElement('div');
    contentEl.className = 'ark-message-content';
    msgEl.appendChild(contentEl);

    if (isAssistantMessage(message)) {
      if (options.live === true) {
        this.bindLive(msgEl, contentEl, message.content);
      } else {
        this.deps.renderMarkdown(contentEl, message.content);
      }
      for (const call of message.toolCalls) {
        const card = this.buildToolCard(call);
        msgEl.appendChild(card);
        this.toolCardEls.set(call.call_id, card);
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

  /** Append a tool card to the turn's assistant bubble. */
  addToolCall(call: ToolCall): void {
    const msgEl = this.liveMsgEl ?? this.msgEls[this.msgEls.length - 1];
    if (msgEl === undefined) return;
    const card = this.buildToolCard(call);
    msgEl.appendChild(card);
    this.toolCardEls.set(call.call_id, card);
  }

  /** Fill in the result of a tool card that is already on screen. */
  setToolResult(call: ToolCall): void {
    const card = this.toolCardEls.get(call.call_id);
    if (card === undefined) return;
    this.fillToolCard(card, call);
  }

  /**
   * Close out the turn: turn the streamed plain text into markdown, in the same bubble.
   *
   * Returns true when there was streamed text to render.
   */
  finishTurn(): boolean {
    const contentEl = this.liveContentEl;
    const text = this.liveTextNode?.data ?? null;
    this.liveMsgEl = null;
    this.liveContentEl = null;
    this.liveTextNode = null;
    if (contentEl === null || text === null || text === '') return false;
    // Same element, same position in the list: only its content changes, so nothing can flash.
    this.deps.renderMarkdown(contentEl, text);
    return true;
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

  private buildToolCard(call: ToolCall): HTMLElement {
    // Built detached and filled before it is attached, so it never appears as an empty box.
    const card = this.doc.createElement('div');
    card.className = 'ark-tool-call';
    this.fillToolCard(card, call);
    return card;
  }

  /** Document to create elements with — the panel's own when mounted, else the ambient one. */
  private get doc(): Document {
    const root = this.root;
    return root === null ? document : root.ownerDocument;
  }

  private fillToolCard(card: HTMLElement, call: ToolCall): void {
    const doc = card.ownerDocument;
    card.replaceChildren();

    const header = doc.createElement('div');
    header.className = 'ark-tool-call-header';
    const name = doc.createElement('span');
    name.textContent = call.tool;
    const toggle = doc.createElement('span');
    toggle.className = 'ark-tool-call-toggle';
    toggle.textContent = call.expanded ? '▼' : '▶';
    header.appendChild(name);
    header.appendChild(toggle);
    header.addEventListener('click', () => {
      const updated = this.deps.toggleToolCall(call.call_id);
      if (updated !== undefined) this.fillToolCard(card, updated);
    });
    card.appendChild(header);

    if (!call.expanded) return;

    const args = doc.createElement('div');
    args.className = 'ark-tool-call-args';
    args.textContent = call.arguments;
    card.appendChild(args);

    const result = call.result;
    if (result === undefined) return;
    const resultEl = doc.createElement('div');
    resultEl.className = `ark-tool-result ${result.ok ? 'ark-tool-result-ok' : 'ark-tool-result-error'}`;
    // Tool output is plain text (paths, line numbers, raw note bodies), not markdown.
    resultEl.textContent = result.result;
    this.deps.linkify(resultEl);
    card.appendChild(resultEl);
  }
}
