import { ItemView, MarkdownRenderer, MarkdownView, Notice, TFile, setIcon, type EventRef, type WorkspaceLeaf } from 'obsidian';

// `Editor.getVisibleRange()` exists on the runtime editor but is missing from the published
// obsidian.d.ts (the official docs compile from it, so it is undocumented there too). This
// augmentation only names what Obsidian already ships; without it the workbench focus cannot
// tell the server which lines the user is looking at.
declare module 'obsidian' {
  interface Editor {
    getVisibleRange(): { from: EditorPosition; to: EditorPosition };
  }
}
import type { ArkMcpClient } from './mcpClient';
import {
  type ChatState,
  type PendingAction,
  type ToolCall,
  type TurnCost,
  addUserMessage,
  applyEvent,
  composerAction,
  initialChatState,
  resetChatState,
  restoreChatState,
  setUndoResult,
  startStreaming,
  stopStreaming,
  toggleToolCall as toggleToolCallInState,
  updateActionState,
} from './chatModel';
import {
  type ChatAttachment,
  type ConnectionState,
  type SSEEvent,
  type SessionSummary,
  type WorkbenchFocus,
  deleteSession,
  endSession,
  fetchModelTiers,
  listSessions,
  loadSession,
  parseSSE,
  probeConnection,
  renameSession,
  sendActionDecision,
  sendChatRequest,
  sendSteer,
  sendTurnFeedback,
} from './chatClient';
import { createTierSelector, tierChoiceExists, type Tier } from './tiers';
import type { ArkSettings } from './settings';
import { settingsProblem } from './settings';
import { generatePrompt, type CurrentNoteCommand } from './currentNoteCommands';
import { parseUndoResult } from './undoResultParser';
import { ChatPanel, isAssistantMessage, shouldAnimate } from './chatPanel';
import { linkifyNotePaths } from './markdownRender';
import { planStreamAction } from './streamUpdate';
import { renderEmptyState, renderStatusBadge } from './primitiveMount';
import { ACTION_LABELS, describeError, type ErrorAction } from './errorText';
import { sessionAge, sessionMeta, sessionTitle } from './sessionText';
import { renderPendingAction as renderPendingActionCard } from './pendingActionCard';
import { VERIFY_SOURCES_PROMPT, renderTurnFeedback } from './turnFeedback';
import { collectWorkbenchFocus, type WorkbenchDeps } from './workbenchFocus';
import type { ReviseRequest } from './annotationsView';
import { TurnDiffModal } from './turnDiffModal';
import {
  REVISE_DIFF_LABEL,
  REVISE_UNDO_LABEL,
  reviseBubbleActions,
  shouldRefreshAnnotations,
} from './reviseTurn';

export const CHAT_VIEW_TYPE = 'ark-chat';

/**
 * The chat panel.
 *
 * The panel is built once and then *updated*: during a turn, text is appended to the bubble that is
 * already on screen and structural events touch only the element they concern (see
 * `planStreamAction` and `chatPanel`). Rebuilding the panel per event is what used to make the view
 * flash mid-reply — it replayed the entry animation on every message, reset the scroll position and
 * discarded the composer's state.
 */
export class ChatView extends ItemView {
  private state: ChatState;
  private sessionId: string | null = null;
  /** The open conversation's title, shown on the session button. */
  private sessionTitle = '';
  private abortController: AbortController | null = null;

  private drawerEl: HTMLElement | null = null;
  private sessionsOpen = false;

  private messagesEl: HTMLElement | null = null;
  private inputEl: HTMLTextAreaElement | null = null;
  private sendBtnEl: HTMLButtonElement | null = null;
  private undoBtnEl: HTMLButtonElement | null = null;
  /** Item cards plugin views offered via `attachToChat`, sent once with the next message. */
  private pendingAttachments: ChatAttachment[] = [];
  private attachmentBarEl: HTMLElement | null = null;
  /**
   * The note this turn is revising, while a revision turn runs. Set by `startReviseTurn` and read
   * when the turn closes: a turn that resolved remarks must refresh the `批注` tab and the editor
   * underlines, and this is how it knows the turn was a revision even when it committed nothing.
   */
  private revisingNote: string | null = null;

  /** The connection light: one element, three words. */
  private connEl: HTMLElement | null = null;
  private connTimer: number | null = null;
  /** The model tiers the server serves, and the one the user picked for the next turn. */
  private tiers: Tier[] = ['auto', 'chat'];
  private tier: Tier = 'auto';
  private tierEl: HTMLElement | null = null;
  private menuEl: HTMLElement | null = null;
  /** "总结 / 整理 / 询问" only mean something for the open note, so they live next to its name. */
  private ctxBarEl: HTMLElement | null = null;
  private ctxEvents: EventRef[] = [];
  /** The conversation this panel had open last time, for a "上次" mark in the drawer. */
  private readonly lastSessionId: string;

  private readonly panel = new ChatPanel({
    renderMarkdown: (container, markdown) => void this.renderMarkdown(container, markdown),
    linkify: (container) => this.linkify(container),
    toggleToolCall: (callId) => this.toggleToolCall(callId),
    openNote: (path) => this.openNote(path),
    renderTurnFeedback: (container, turnId) => this.renderTurnFeedback(container, turnId),
  });

  /** Rendered HTML per markdown source, so a rebuild does not blank replies already on screen. */
  private readonly htmlCache = new Map<string, string>();

  constructor(
    leaf: WorkspaceLeaf,
    private readonly getClient: () => ArkMcpClient,
    private readonly getSettings: () => ArkSettings,
    /** Switch to the settings tab; absent when the chat runs as its own view. */
    private readonly openSettings?: () => void,
    /** Remember which conversation is open, so the next launch can point at it. */
    private readonly onSessionChange?: (sessionId: string) => void,
    /**
     * How many remarks still wait on the note in front, from the plugin's annotation cache.
     * Absent when the chat runs without one (its own view), in which case the focus simply
     * carries no count rather than a wrong `0`.
     */
    private readonly openAnnotations?: () => number,
    /**
     * Something a turn did may have changed the review remarks (it committed a snapshot, or it was
     * a revision). The shell owns the `批注` tab and the editor underlines, so it is the shell that
     * reloads them; absent when the chat runs as its own view, in which case there is nothing to
     * keep in sync.
     */
    private readonly onAnnotationsStale?: () => void,
  ) {
    super(leaf);
    this.state = initialChatState();
    this.lastSessionId = getSettings().lastSessionId;
  }

  /** Element to render into when embedded in the main view; null when used as a standalone view. */
  host: HTMLElement | null = null;

  private get root(): HTMLElement {
    return this.host ?? this.containerEl;
  }

  private get mcpClient(): ArkMcpClient {
    return this.getClient();
  }

  private get settings(): ArkSettings {
    return this.getSettings();
  }

  getViewType(): string {
    return CHAT_VIEW_TYPE;
  }

  getDisplayText(): string {
    return 'Ark Chat';
  }

  getIcon(): string {
    return 'message-square';
  }

  async onOpen(): Promise<void> {
    this.render();
    void this.refreshConnection();
    this.connTimer = window.setInterval(() => void this.refreshConnection(), 30_000);
    // The context bar names whichever note is in front, so it has to follow the workspace.
    // `rename` lives on the vault, not the workspace, and it only matters because the bar shows a
    // path: a note renamed while the panel is open would otherwise keep pointing at the old one.
    this.ctxEvents = [
      this.app.workspace.on('file-open', () => this.refreshContextBar()),
      this.app.workspace.on('active-leaf-change', () => this.refreshContextBar()),
      this.app.vault.on('rename', () => this.refreshContextBar()),
    ];
  }

  async onClose(): Promise<void> {
    if (this.connTimer !== null) {
      window.clearInterval(this.connTimer);
      this.connTimer = null;
    }
    for (const ref of this.ctxEvents) this.app.workspace.offref(ref);
    this.ctxEvents = [];
  }

  /** Paint the light. Never blocks the chat: a red light and a working composer beat a modal. */
  private async refreshConnection(): Promise<void> {
    if (!this.connEl) return;
    const settings = this.getSettings();
    const state: ConnectionState = settingsProblem(settings)
      ? 'unreachable'
      : await probeConnection(settings.serverUrl, settings.token);
    const label = state === 'ok' ? '已连接' : state === 'unauthorized' ? 'token 被拒绝' : '未连接';
    this.connEl.dataset.state = state;
    this.connEl.title = `${settings.serverUrl}${this.app.vault?.getName?.() ? ` · ${this.app.vault.getName()}` : ''}`;
    const text = this.connEl.querySelector<HTMLElement>('.ark-conn-label');
    if (text) text.setText(label);
    // While we know the server answers, also learn which tiers it serves, so the selector
    // tracks an ark.toml edit without reopening the panel. Failures keep the default pair.
    if (state === 'ok') {
      const tiers = await fetchModelTiers(settings.serverUrl, settings.token);
      if (tiers.join(',') !== this.tiers.join(',')) {
        this.tiers = tiers;
        this.renderTierSelector();
      }
    }
  }

  /** Rebuild the tier selector in place; hidden entirely when only auto/chat serve. */
  private renderTierSelector(): void {
    const host = this.tierEl;
    if (!host) return;
    host.empty();
    if (!tierChoiceExists(this.tiers)) return;
    host.appendChild(createTierSelector(this.tiers, this.tier, (tier) => {
      this.tier = tier;
    }));
  }

  /**
   * Repaint the context bar for whatever note is in front.
   *
   * Called on render and on workspace events, and it touches only its own row: the rest of the
   * panel (scroll position, a half-typed message, a running turn) must survive the user clicking
   * around in the vault.
   */
  private refreshContextBar(): void {
    const bar = this.ctxBarEl;
    if (!bar) return;
    bar.empty();

    const file = this.app.workspace.getActiveFile();
    if (!file) {
      bar.toggleClass('ark-ctx-bar-empty', true);
      return;
    }
    bar.toggleClass('ark-ctx-bar-empty', false);

    const note = bar.createEl('button', {
      cls: 'ark-ctx-note',
      attr: { type: 'button', title: `打开 ${file.path}`, 'aria-label': `当前笔记 ${file.path}` },
    });
    setIcon(note.createSpan({ cls: 'ark-ctx-note-icon' }), 'file-text');
    note.createSpan({ cls: 'ark-ctx-note-path', text: file.path });
    note.onclick = () => void this.app.workspace.getLeaf(false).openFile(file);

    const actions = bar.createDiv({ cls: 'ark-ctx-actions' });
    const chip = (text: string, onClick: () => void): void => {
      const button = actions.createEl('button', { cls: 'ark-ctx-chip', text, attr: { type: 'button' } });
      button.onclick = onClick;
    };
    chip('总结', () => this.executeCurrentNoteCommand('summarize'));
    chip('整理', () => this.executeCurrentNoteCommand('organize'));
    chip('询问', () => this.promptAskAboutNote());
  }

  /** Send a user message programmatically (called from commands). */
  sendUserMessage(content: string): void {
    if (content && !this.state.streaming) {
      void this.sendMessage(content);
    }
  }

  /**
   * The Obsidian reading the workbench collector needs, in shell-owned types.
   *
   * The workspace/editor calls stay here (the view shell imports obsidian); the pure
   * collector (`workbenchFocus.ts`) builds the wire shape from these plain values so the
   * request construction stays testable without the obsidian package. An empty selection
   * means the user selected nothing, and an editor-less workspace has no visible range.
   */
  private workbenchDeps(): WorkbenchDeps {
    const file = this.app.workspace.getActiveFile();
    const view = this.app.workspace.getActiveViewOfType(MarkdownView);
    const range = view ? view.editor.getVisibleRange() : null;
    const deps: WorkbenchDeps = {
      activePath: file?.path ?? null,
      visibleRange: range ? [range.from.line, range.to.line] : null,
      selection: view?.editor.getSelection() || null,
    };
    // The count is read at send time from the live cache, so switching notes cannot carry the
    // previous note's tally into this request; a chat without a cache carries no field at all.
    if (this.openAnnotations !== undefined && deps.activePath !== null) {
      return { ...deps, openAnnotationsCount: this.openAnnotations() };
    }
    return deps;
  }

  /**
   * Take an item card a plugin view offered (a collect entry, a task), showing it as a chip
   * above the composer. The card rides the next send as `ark.workbench.attachments` and is
   * then gone; until then it can be removed one by one.
   */
  attachToChat(item: ChatAttachment): void {
    if (!item || typeof item.kind !== 'string' || item.kind.trim() === '') return;
    this.pendingAttachments.push(item);
    this.refreshAttachments();
  }

  /**
   * `一键交给 Agent 改稿` / `单条让 Agent 改`: open a revision turn for these remarks.
   *
   * The message is the panel's (`AnnotationsView.revisePrompt`), so the transcript shows the user
   * asking for exactly what the panel promised to do. `revisingNote` is the one fact this shell
   * keeps about it: when the turn closes, it is what says "the annotation list may be stale even
   * if nothing was committed".
   */
  startReviseTurn(request: ReviseRequest): void {
    if (this.state.streaming) {
      new Notice('这一轮还在运行：等它结束，或按停止后再交给 Agent 改稿。');
      return;
    }
    this.revisingNote = request.notePath;
    this.sendUserMessage(request.prompt);
  }

  /** Repaint the composer's attachment chips; an empty list collapses the bar. */
  private refreshAttachments(): void {
    const bar = this.attachmentBarEl;
    if (bar === null) return;
    bar.empty();
    bar.toggleClass('ark-attachments-empty', this.pendingAttachments.length === 0);
    this.pendingAttachments.forEach((item, index) => {
      const label = item.title || item.path || item.id || item.kind;
      const chip = bar.createEl('span', { cls: 'ark-attachment-chip' });
      chip.setAttribute('title', item.snippet ? `${label} · ${item.snippet}` : label);
      chip.createSpan({ cls: 'ark-attachment-kind', text: item.kind });
      chip.createSpan({ cls: 'ark-attachment-title', text: label });
      const remove = chip.createEl('button', {
        cls: 'ark-attachment-remove',
        text: '×',
        attr: { type: 'button', 'aria-label': `移除 ${label}` },
      });
      remove.onclick = () => {
        this.pendingAttachments.splice(index, 1);
        this.refreshAttachments();
      };
    });
  }

  /** Pre-fill the input with an ask prompt template (called from commands). */
  prefillAskPrompt(notePath: string): void {    const textarea = this.inputEl ?? this.root.querySelector<HTMLTextAreaElement>('.ark-input');
    if (textarea) {
      textarea.value = ` (regarding ${notePath})`;
      textarea.focus();
      textarea.setSelectionRange(0, 0);
    }
  }

  /**
   * Build the whole panel.
   *
   * Only for mounting, a tab switch, a new conversation, or a state change that genuinely reshapes
   * the list (an approval decision, an undo). Streaming never calls this.
   */
  private render(): void {
    const containerEl = this.root;
    containerEl.empty();
    containerEl.addClass('ark-chat-view');

    // Toolbar. The stop control moved onto the send button: one button with two meanings beats a
    // row of five, and the row was crowding the reply out of the panel.
    const toolbar = containerEl.createDiv({ cls: 'ark-chat-toolbar' });
    const iconButton = (parent: HTMLElement, icon: string, label: string, onClick: () => void): HTMLButtonElement => {
      const button = parent.createEl('button', {
        cls: 'ark-icon-btn',
        attr: { type: 'button', 'aria-label': label, title: label },
      });
      setIcon(button, icon);
      button.onclick = onClick;
      return button;
    };
    // Which conversation this is, and the way back to the others. The list sits under the bar
    // rather than over the messages: an overlay would need its own scroll and focus handling.
    const sessionBtn = toolbar.createEl('button', {
      cls: 'ark-session-btn',
      attr: { type: 'button', 'aria-label': '会话列表', title: '会话列表' },
    });
    setIcon(sessionBtn.createSpan({ cls: 'ark-session-btn-icon' }), 'messages-square');
    sessionBtn.createSpan({ cls: 'ark-session-btn-title', text: this.sessionTitle || '新对话' });
    sessionBtn.onclick = () => void this.toggleSessions();

    // One row, four things: the light says whether the server answers, and the two icon buttons
    // carry what used to be five text chips. The panel is narrow; prose wins over chrome.
    const actions = toolbar.createDiv({ cls: 'ark-toolbar-actions' });
    this.connEl = actions.createSpan({ cls: 'ark-conn', attr: { 'aria-live': 'polite' } });
    this.connEl.createSpan({ cls: 'ark-conn-dot' });
    this.connEl.createSpan({ cls: 'ark-conn-label', text: '检查中…' });
    // The tier selector fills in once the connection probe reports what the server serves;
    // until then (and when no fast/deep tier is configured) it stays empty and invisible.
    this.tierEl = actions.createDiv({ cls: 'ark-tier' });
    this.renderTierSelector();
    iconButton(actions, 'plus', '新对话', () => void this.newConversation());
    const moreBtn = iconButton(actions, 'more-horizontal', '更多', () => this.toggleMenu());
    moreBtn.addClass('ark-menu-btn');

    this.menuEl = actions.createDiv({ cls: 'ark-menu' });
    this.menuEl.hidden = true;
    const item = (text: string, onClick: () => void): HTMLButtonElement => {
      const button = this.menuEl!.createEl('button', { text, cls: 'ark-menu-item', attr: { type: 'button' } });
      button.onclick = () => {
        this.closeMenu();
        onClick();
      };
      return button;
    };
    item('撤销本轮', () => void this.undo());
    if (this.openSettings) item('设置', () => this.openSettings?.());

    this.drawerEl = containerEl.createDiv({ cls: 'ark-sessions' });
    if (this.sessionsOpen) {
      this.drawerEl.classList.add('ark-sessions-open');
      void this.fillDrawer();
    }

    // Context bar: which note the next three commands would touch. Empty (and hidden) when no
    // note is open, because "总结" with nothing to summarise is a button that can only fail.
    this.ctxBarEl = containerEl.createDiv({ cls: 'ark-ctx-bar' });
    this.refreshContextBar();

    // Message list. Messages the user has already seen do not animate again.
    const messagesEl = (this.messagesEl = containerEl.createDiv({ cls: 'ark-messages' }));
    const alreadyDrawn = this.panel.seen;
    this.panel.mount(messagesEl);
    const lastIndex = this.state.messages.length - 1;
    this.state.messages.forEach((msg, index) => {
      const live = index === lastIndex && this.state.streaming && isAssistantMessage(msg);
      this.panel.appendMessage(msg, { animate: shouldAnimate(index, alreadyDrawn), live });
    });

    if (this.state.pendingAction) this.renderPendingAction(messagesEl, this.state.pendingAction);
    if (this.state.undoResult) {
      messagesEl.createDiv({
        cls: 'ark-undo-result',
        text: `已撤销 ${this.state.undoResult.commit}（${this.state.undoResult.files} 个文件）`,
      });
    }
    if (this.state.error) this.renderError(messagesEl, this.state.error);

    // Replay the per-turn footers after a full repaint. `render()` empties the container, so the
    // bars `finishTurn()` drew are gone with the old nodes: switching tabs, opening a session or
    // starting a new conversation used to lose a finished turn's cost line and its
    // `查看双栏 Diff` / `撤销本轮` buttons while the turn itself stayed in the transcript. The
    // data is all still in `state`, so draw it again rather than dropping it.
    this.replayTurnFooters();

    // Composer
    const inputContainer = containerEl.createDiv({ cls: 'ark-input-area' });
    this.attachmentBarEl = inputContainer.createDiv({ cls: 'ark-attachments ark-attachments-empty' });
    this.refreshAttachments();
    const inputRow = inputContainer.createDiv({ cls: 'ark-input-row' });
    const textarea = (this.inputEl = inputRow.createEl('textarea', {
      cls: 'ark-input',
      attr: { rows: '1', placeholder: '输入消息…', 'aria-label': '消息' },
    }));
    const sendBtn = (this.sendBtnEl = inputRow.createEl('button', {
      cls: 'ark-send-btn',
      attr: { type: 'button' },
    }));
    const send = (): void => {
      const text = textarea.value.trim();
      const action = composerAction(this.state.streaming, text);
      if (action === 'none') return;
      if (action === 'steer') {
        // A running turn takes the same Enter press as an interjection: the server merges
        // it between tool batches and the stream carries back an ark.steer event, which is
        // what renders the bubble. The input only clears once the server has queued it.
        void this.steer(text, textarea);
        return;
      }
      textarea.value = '';
      this.autosizeInput(textarea);
      void this.sendMessage(text);
    };
    // One button, two meanings: send while idle, stop while a turn is running.
    sendBtn.onclick = () => {
      if (this.state.streaming) this.stop();
      else send();
    };
    textarea.oninput = () => {
      this.autosizeInput(textarea);
      this.syncSendButton();
    };
    textarea.onkeydown = (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        send();
      }
    };
    inputContainer.createDiv({ cls: 'ark-hint', text: 'Enter 发送 · 运行中 Enter=插话 · Shift+Enter 换行' });

    this.syncToolbar();
    this.syncInputState();
    this.scrollToBottom();
  }

  private syncInputState(): void {
    if (this.inputEl) {
      // The composer stays usable while a turn runs: the same Enter press is now a mid-turn
      // interjection (`composerAction`), so disabling the textarea would leave the steer
      // loop with no entry at all. The placeholder says which meaning Enter carries now.
      this.inputEl.disabled = false;
      this.inputEl.placeholder = this.state.streaming ? '运行中——输入内容按 Enter 插话…' : '输入消息…';
    }
    this.syncSendButton();
  }

  /**
   * Point the send button at what it will actually do.
   *
   * Disabled only when there is nothing to send; while a turn runs it stays live and becomes a
   * stop control, because "I want to stop this" must never require hunting for another button.
   */
  private syncSendButton(): void {
    const button = this.sendBtnEl;
    if (button === null) return;
    const streaming = this.state.streaming;
    button.toggleClass('ark-send-btn--stop', streaming);
    const label = streaming ? '停止' : '发送';
    button.setAttribute('aria-label', label);
    button.setAttribute('title', streaming ? '停止这一轮' : '发送（Enter）');
    setIcon(button, streaming ? 'square' : 'arrow-up');
    button.disabled = !streaming && (this.inputEl?.value.trim() ?? '') === '';
  }

  /** Grow the composer with its content, up to the height the stylesheet allows. */
  private autosizeInput(textarea: HTMLTextAreaElement): void {
    textarea.style.height = 'auto';
    textarea.style.height = `${Math.min(textarea.scrollHeight, 160)}px`;
  }

  private toggleMenu(): void {
    if (!this.menuEl) return;
    const open = this.menuEl.hidden;
    this.menuEl.hidden = !open;
    this.menuEl.classList.toggle('ark-menu-open', open);
    if (open) {
      // Any click elsewhere closes it; a menu that outlives its pointer is a trap in a side panel.
      window.setTimeout(() => {
        const close = (event: MouseEvent): void => {
          if (this.menuEl?.contains(event.target as Node)) return;
          this.closeMenu();
          document.removeEventListener('mousedown', close, true);
        };
        document.addEventListener('mousedown', close, true);
      }, 0);
    }
  }

  private closeMenu(): void {
    if (!this.menuEl) return;
    this.menuEl.hidden = true;
    this.menuEl.classList.remove('ark-menu-open');
  }

  private syncToolbar(): void {
    if (this.undoBtnEl) this.undoBtnEl.hidden = !this.state.lastSnapshot;
  }

  private scrollToBottom(): void {
    if (this.messagesEl) this.messagesEl.scrollTop = this.messagesEl.scrollHeight;
  }

  /** Flip a tool card and return the updated call, for the panel to re-render it in place. */
  private toggleToolCall(callId: string): ToolCall | undefined {
    this.state = toggleToolCallInState(this.state, callId);
    const last = this.state.messages[this.state.messages.length - 1];
    if (last === undefined || !isAssistantMessage(last)) return undefined;
    return last.toolCalls.find((call) => call.call_id === callId);
  }

  /**
   * Render assistant output as markdown, then link vault paths in the prose.
   *
   * The container shows its source until the renderer finishes, so a bubble is never blank.
   */
  private async renderMarkdown(container: HTMLElement, markdown: string): Promise<void> {
    if (markdown === '') return;

    const cached = this.htmlCache.get(markdown);
    if (cached !== undefined) {
      container.innerHTML = cached;
      this.linkify(container);
      return;
    }

    container.setText(markdown);
    const staging = document.createElement('div');
    try {
      await MarkdownRenderer.render(this.app, markdown, staging, '', this);
    } catch {
      // Rendering is decoration: raw text beats an empty bubble.
      return;
    }
    // The bubble may have been rebuilt while the renderer ran; only write into a live one.
    if (!container.isConnected) return;
    const html = staging.innerHTML;
    container.innerHTML = html;
    // Cache the renderer's output *before* linkification adds click handlers.
    if (this.htmlCache.size > 200) this.htmlCache.clear();
    this.htmlCache.set(markdown, html);
    this.linkify(container);
  }

  /** Turn vault paths in a rendered block into clickable links. */
  private linkify(container: HTMLElement): void {
    const files = this.app.vault.getMarkdownFiles().map((f) => f.path);
    linkifyNotePaths(container, files, (path) => this.openNote(path));
  }

  private renderPendingAction(container: HTMLElement, action: PendingAction): void {
    // The card itself lives in its own module so it can be tested without an Obsidian workspace.
    renderPendingActionCard(container, action, {
      approve: (id, reason) => void this.approveAction(id, reason),
      reject: (id, reason) => void this.rejectAction(id, reason),
    });
  }

  /**
   * Render a failed turn as an alert: what happened, the server's own words, and one way forward.
   *
   * The code is kept as `data-code` and a tooltip rather than printed: it helps when someone
   * reports a bug, but it is not what the person is trying to read.
   */
  private renderError(container: HTMLElement, error: { code: string; message: string; category?: string }): void {
    const presentation = describeError(error.code, error.message);
    const errorEl = container.createDiv({ cls: 'ark-error' });
    const configCodes = ['budget', 'model', 'configuration'];
    errorEl.addClass(configCodes.includes(error.code) ? 'ark-error-config' : 'ark-error-runtime');
    errorEl.setAttribute('data-code', error.code);
    // The layer (`ark.error.category`) rides in the tooltip for bug reports; the reader
    // sees the title and the sentence, not the taxonomy.
    errorEl.setAttribute('title', `ark.error: ${error.code}${error.category ? ` · ${error.category}` : ''}`);

    errorEl.createDiv({ cls: 'ark-error-title', text: presentation.title });
    const detail = error.message.trim();
    if (detail !== '') errorEl.createDiv({ cls: 'ark-error-message', text: detail });
    errorEl.createDiv({ cls: 'ark-error-hint', text: presentation.hint });

    const action = this.availableErrorAction(presentation.action);
    if (action === null) return;

    const actions = errorEl.createDiv({ cls: 'ark-error-actions' });
    const button = actions.createEl('button', {
      cls: 'ark-btn ark-btn-secondary',
      text: ACTION_LABELS[action],
      attr: { type: 'button' },
    });
    button.onclick = () => this.runErrorAction(action);
  }

  /** Drop the settings action when this instance has no tab to switch to. */
  private availableErrorAction(action: ErrorAction | null): ErrorAction | null {
    if (action === 'settings' && this.openSettings === undefined) return null;
    return action;
  }

  private runErrorAction(action: ErrorAction): void {
    switch (action) {
      case 'settings':
        this.openSettings?.();
        return;
      case 'new-conversation':
        void this.newConversation();
        return;
      case 'retry':
        this.retryLastTurn();
        return;
    }
  }

  /** Resend the last thing the user asked, as a fresh attempt. */
  private retryLastTurn(): void {
    for (let index = this.state.messages.length - 1; index >= 0; index -= 1) {
      const message = this.state.messages[index];
      if (message !== undefined && message.role === 'user') {
        void this.sendMessage(message.content);
        return;
      }
    }
  }

  /** Send a mid-turn interjection (`steer`) for the running turn; the stream never cuts. */
  private async steer(content: string, textarea: HTMLTextAreaElement): Promise<void> {
    if (this.sessionId === null) {
      new Notice('当前没有运行中的会话，无法插话');
      return;
    }
    try {
      await sendSteer(this.settings.serverUrl, this.settings.token, this.sessionId, content);
    } catch (err: any) {
      // A 409 means there is nothing to steer (the turn just closed). The text stays in the
      // input, so the user's words are never silently dropped by a race with the turn's end.
      new Notice(`插话未送达：${err?.message ?? err}`);
      return;
    }
    textarea.value = '';
    this.autosizeInput(textarea);
  }

  private async sendMessage(content: string): Promise<void> {
    const problem = settingsProblem(this.settings);
    if (problem) {
      new Notice(problem);
      return;
    }
    if (this.messagesEl === null) this.render();

    this.state = addUserMessage(this.state, content);
    this.state = startStreaming(this.state);
    const userMessage = this.state.messages[this.state.messages.length - 1];
    this.panel.appendMessage(userMessage, { animate: true });
    this.syncInputState();
    this.scrollToBottom();

    try {
      this.abortController = new AbortController();
      // Attachment chips burn after one send: they ride this request's workbench focus and the
      // bar empties, whether or not the turn succeeds. The active note is read fresh here too,
      // so every request carries exactly the focus the user is looking at now.
      const ark: { session_id?: string; workbench?: WorkbenchFocus; tier?: Tier } = {};
      if (this.sessionId) ark.session_id = this.sessionId;
      const workbench = collectWorkbenchFocus(this.workbenchDeps(), this.pendingAttachments);
      if (workbench) ark.workbench = workbench;
      // The server falls back to chat when the chosen tier is not configured; the
      // trajectory records the substitution, so a missing fast/deep never fails a turn.
      ark.tier = this.tier;
      this.pendingAttachments = [];
      this.refreshAttachments();
      const request = {
        model: this.settings.model || 'deepseek-flash',
        messages: this.state.messages.map((m) => ({ role: m.role, content: m.content })),
        stream: true as const,
        ark,
      };

      const stream = await sendChatRequest(
        this.settings.serverUrl,
        this.settings.token,
        request,
        this.abortController.signal
      );

      await this.processStream(stream);
    } catch (err: any) {
      if (err.name !== 'AbortError') new Notice(err.message);
      this.finishTurn();
    }
  }

  /**
   * Drive the stream by updating the DOM, never by rebuilding it.
   *
   * Every event resolves to the one small change it needs; a token extends the bubble already on
   * screen. The single rebuild of the turn is the markdown render at the end (`finishTurn`).
   */
  private async processStream(stream: ReadableStream<Uint8Array>): Promise<void> {
    for await (const event of parseSSE(stream)) {
      if ('type' in event && event.type === 'ark.session') {
        this.sessionId = event.session_id;
        this.onSessionChange?.(event.session_id);

        // The server names the conversation after its first user message; the bar should not keep
        // saying 新对话 once there is a name to show.
        if (this.sessionTitle === '') {
          const first = this.state.messages.find((message) => message.role === 'user');
          if (first) this.sessionTitle = first.content.trim().split('\n')[0].slice(0, 24);
        }
      }
      const before = this.state;
      this.state = applyEvent(this.state, event);
      const changed = this.state !== before;

      const action = planStreamAction(event, changed, this.panel.hasLiveBubble);
      switch (action.kind) {
        case 'skip':
          break;
        case 'append-delta':
          this.panel.appendDelta(action.delta);
          break;
        case 'create-bubble': {
          const index = this.state.messages.length - 1;
          const message = this.state.messages[index];
          if (message !== undefined && isAssistantMessage(message)) {
            this.panel.ensureLiveBubble(index, message);
          }
          break;
        }
        case 'references': {
          // References usually arrive before the first token: the bubble opens here so the
          // chips sit above the body that is about to stream.
          const index = this.state.messages.length - 1;
          const message = this.state.messages[index];
          if (message !== undefined && isAssistantMessage(message)) {
            this.panel.ensureLiveBubble(index, message);
            this.panel.addReferences(message.references ?? []);
          }
          break;
        }
        default:
          if (!('delta' in event)) this.applyStructural(event);
          break;
      }
      if (changed) this.scrollToBottom();
    }
    this.finishTurn();
  }

  /**
   * Update the panel for an event that is not text.
   *
   * Each case touches only the element it concerns, so the rest of the panel — including the
   * composer and the scroll position — is left alone.
   */
  private applyStructural(event: SSEEvent): void {
    if ('delta' in event) return;

    switch (event.type) {
      case 'ark.tool_call': {
        const last = this.state.messages[this.state.messages.length - 1];
        if (last === undefined || !isAssistantMessage(last)) return;
        const call = last.toolCalls[last.toolCalls.length - 1];
        if (call === undefined) return;
        this.panel.addToolCall(call);
        return;
      }

      case 'ark.tool_result': {
        const last = this.state.messages[this.state.messages.length - 1];
        if (last === undefined || !isAssistantMessage(last)) return;
        const call = last.toolCalls.find((c) => c.call_id === event.call_id);
        if (call === undefined) return;
        this.panel.setToolResult(call);
        return;
      }

      case 'ark.snapshot':
        // The snapshot is the only event that says how many model steps a turn has taken and what
        // each one cost, so the trace header can count them without a separate event type.
        if (typeof event.step === 'number') {
          this.panel.setStep(event.step, {
            durationMs: event.duration_ms,
            inputTokens: event.usage?.prompt,
            outputTokens: event.usage?.completion,
          });
        }
        if (event.totals !== undefined) {
          this.panel.setTurnTotals(event.totals.input, event.totals.output);
        }
        this.syncToolbar();
        return;

      case 'ark.pending_action':
        if (this.messagesEl !== null && this.state.pendingAction !== null) {
          this.renderPendingAction(this.messagesEl, this.state.pendingAction);
        }
        this.syncToolbar();
        return;

      case 'ark.error':
        if (this.messagesEl !== null && this.state.error !== null) {
          this.renderError(this.messagesEl, this.state.error);
        }
        this.syncInputState();
        return;

      case 'ark.failover': {
        // The switch is already recorded on the turn's state; the trace gets one quiet
        // line. The bubble is ensured first because the switch can precede any text.
        const index = this.state.messages.length - 1;
        const last = this.state.messages[index];
        if (last !== undefined && isAssistantMessage(last)) {
          const notice = last.failovers?.[last.failovers.length - 1];
          if (notice !== undefined) {
            this.panel.ensureLiveBubble(index, last);
            this.panel.addFailover(notice);
          }
        }
        return;
      }

      default:
        return;
    }
  }

  /** Close out a turn: stop streaming, re-enable the composer, render the reply as markdown. */
  private finishTurn(): void {
    this.state = stopStreaming(this.state);
    this.panel.finishTurn();
    this.freezeTurnCost();
    this.attachFeedbackBar();
    this.attachRevisionBar();
    this.refreshAnnotationsAfterTurn();
    this.syncInputState();
    this.syncToolbar();
    this.scrollToBottom();
  }

  /**
   * Copy the finished turn's cost (and its snapshot, if any) onto its assistant message.
   *
   * The panel's live counters are reset by `finishTurn()`, and `render()` empties the container
   * on every repaint. Without this the cost line and the diff/undo buttons belonged to one DOM
   * node: switching tabs, opening another session or starting a new conversation dropped them
   * while the reply stayed in the transcript.
   */
  private freezeTurnCost(): void {
    const cost = this.panel.lastFinishedCost;
    if (cost === null) return;
    this.panel.lastFinishedCost = null;
    const index = this.state.messages.length - 1;
    const message = this.state.messages[index];
    if (message === undefined || !('toolCalls' in message)) return;
    const snapshot = this.state.lastSnapshot;
    const frozen: TurnCost = {
      ...cost,
      snapshot:
        snapshot !== null && snapshot.commit !== undefined && snapshot.commit !== null
          ? { commit: snapshot.commit, files: snapshot.files ?? 0 }
          : null,
    };
    this.state = {
      ...this.state,
      messages: this.state.messages.map((entry, at) =>
        // Narrowed on `toolCalls`, the field only an assistant bubble carries: a plain user
        // message must never acquire a cost line.
        at === index && 'toolCalls' in entry ? { ...entry, turnCost: frozen } : entry,
      ),
    };
  }

  /** Redraw the cost line and the diff/undo buttons for every turn that has them. */
  private replayTurnFooters(): void {
    this.state.messages.forEach((message, index) => {
      // `ChatMessage.role` is the wide `'user' | 'assistant' | 'system'`, so `role` alone cannot
      // narrow the union — `toolCalls` is the field only the assistant bubble carries.
      if (!('toolCalls' in message)) return;
      const cost: TurnCost | undefined = message.turnCost;
      if (cost === undefined) return;
      this.panel.renderTurnCost(index, cost);
      if (cost.snapshot === null || cost.snapshot === undefined) return;
      const slot = this.panel.attachTurnActions(index);
      if (slot === null) return;
      // A repaint always builds fresh nodes, so the two buttons are simply drawn again.
      this.drawRevisionButtons(slot, cost.snapshot.commit, cost.snapshot.files);
    });
  }

  /**
   * Draw `查看双栏 Diff` / `撤销本轮` under a turn that committed a snapshot — or draw nothing.
   *
   * Both actions are about *this turn's* snapshot, so the bar is the turn's own footer rather than
   * the toolbar's `撤销本轮` item (which acts on whatever the latest snapshot was). A turn that
   * wrote nothing gets no bar: two buttons that can only refuse are worse than no buttons.
   */
  private attachRevisionBar(): void {
    const actions = reviseBubbleActions(this.state.lastSnapshot);
    if (actions === null) return;
    const slot = this.panel.attachTurnActions(this.state.messages.length - 1);
    if (slot === null) return;
    if (slot.querySelector('.ark-turn-actions-diff') !== null) return;
    this.drawRevisionButtons(slot, actions.commit, actions.files);
  }

  /**
   * Draw the two buttons a committed turn's footer carries.
   *
   * Shared by the live path (`attachRevisionBar`) and the replay after a repaint
   * (`replayTurnFooters`), so a restored footer behaves exactly like a freshly drawn one.
   */
  private drawRevisionButtons(slot: HTMLElement, commit: string, files: number): void {
    const diff = slot.createEl('button', {
      cls: 'ark-turn-actions-diff',
      text: REVISE_DIFF_LABEL,
      attr: { type: 'button', title: `查看 ${commit.slice(0, 8)} 的改动` },
    });
    diff.onclick = () => void this.showTurnDiff(commit);
    const undo = slot.createEl('button', {
      cls: 'ark-turn-actions-undo',
      text: REVISE_UNDO_LABEL,
      attr: { type: 'button', title: '撤销这一轮的正文修改与批注核销' },
    });
    undo.onclick = () => void this.undoTurn(commit, files);
  }

  /**
   * `查看双栏 Diff`: the snapshot's own diff, rendered by the shared `SplitDiffView`.
   *
   * The diff is fetched from Core's `history` tool with the commit as the filter, so the panel
   * never prints a diff it assembled itself: what the user compares is what git recorded.
   */
  private async showTurnDiff(commit: string): Promise<void> {
    new TurnDiffModal(this.app, commit, async () => {
      const result = await this.mcpClient.history({ limit: 200, diff: true });
      return result.text;
    }).open();
  }

  /**
   * `撤销本轮`: revert the turn's snapshot and refresh everything it touched.
   *
   * The undo is `undo(commit)` — one revert of one commit — which is why the note's text comes back
   * verbatim *and* the remarks the turn settled are `open` again: both live in that commit. The
   * refresh afterwards is the second half of the promise; without it the panel would keep showing
   * the post-revision list while the editor shows the restored text.
   */
  private async undoTurn(commit: string, files: number): Promise<void> {
    try {
      const outcome = parseUndoResult(await this.mcpClient.undo({ commit }));
      if (outcome.kind !== 'ok') {
        new Notice(`撤销失败：${outcome.message}`);
        return;
      }
      this.state = setUndoResult(this.state, { commit, files });
      this.render();
      this.refreshAnnotationsNow();
      new Notice(`已撤销 ${commit}`);
    } catch (err: any) {
      new Notice(`撤销失败：${err.message}`);
    }
  }

  /**
   * After a turn ends, refresh the `批注` tab and the editor underlines when they may be stale.
   *
   * Two reasons, both real: the turn committed a snapshot (it may have resolved remarks), or it
   * was a revision the user asked for (it may have decided every remark was fine). An ordinary
   * question does neither, and must not cause a refetch — the panel would flicker on every turn.
   */
  private refreshAnnotationsAfterTurn(): void {
    const committed = typeof this.state.lastSnapshot?.commit === 'string';
    const revision = this.revisingNote !== null;
    this.revisingNote = null;
    if (!shouldRefreshAnnotations({ committed, revision })) return;
    this.refreshAnnotationsNow();
  }

  /** Ask the shell to reload the annotation list and the editor underlines. */
  private refreshAnnotationsNow(): void {
    this.onAnnotationsStale?.();
  }

  /**
   * Draw the rating bar under the reply that just finished, when its turn id is known.
   *
   * The id rode in on the SSE stream (`ark.session`, then the terminal events) and was
   * bound to the last assistant message by `applyEvent`; without it there is nothing to
   * rate against, so the bubble simply stays without a bar.
   */
  private attachFeedbackBar(): void {
    const last = this.state.messages[this.state.messages.length - 1];
    if (last && isAssistantMessage(last) && last.turnId) {
      this.panel.attachFeedback(last.turnId);
    }
  }

  /** The bubble's rating bar: submit to the sidecar endpoint, verify sources as a follow-up. */
  private renderTurnFeedback(container: HTMLElement, turnId: string): void {
    renderTurnFeedback(container, {
      submit: async (input) => {
        await sendTurnFeedback(this.settings.serverUrl, this.settings.token, turnId, {
          ...input,
          session_id: this.sessionId ?? undefined,
        });
      },
      verifySources: () => this.sendUserMessage(VERIFY_SOURCES_PROMPT),
    });
  }

  private async approveAction(actionId: string, reason?: string): Promise<void> {
    try {
      this.state = updateActionState(this.state, 'approved');
      this.render();

      const stream = await sendActionDecision(
        this.settings.serverUrl,
        this.settings.token,
        actionId,
        'approve',
        reason
      );
      await this.processStream(stream);
    } catch (err: any) {
      if (err.message.includes('409')) {
        this.state = updateActionState(this.state, 'expired');
        this.render();
      }
      new Notice(`操作失败：${err.message}`);
    }
  }

  private async rejectAction(actionId: string, reason?: string): Promise<void> {
    try {
      this.state = updateActionState(this.state, 'rejected');
      this.render();

      const stream = await sendActionDecision(
        this.settings.serverUrl,
        this.settings.token,
        actionId,
        'reject',
        reason
      );
      await this.processStream(stream);
    } catch (err: any) {
      if (err.message.includes('409')) {
        this.state = updateActionState(this.state, 'expired');
        this.render();
      }
      new Notice(`操作失败：${err.message}`);
    }
  }

  private stop(): void {
    if (this.abortController) {
      this.abortController.abort();
      this.abortController = null;
    }
  }

  private async undo(): Promise<void> {
    const snapshot = this.state.lastSnapshot;
    if (!snapshot) return;
    // The server sends `commit: null` for a turn that wrote nothing: there is no snapshot
    // of it to undo, and "已撤销 null" would be a lie.
    if (typeof snapshot.commit !== 'string' || snapshot.commit === '') return;

    try {
      const outcome = parseUndoResult(await this.mcpClient.undo({ commit: snapshot.commit }));
      if (outcome.kind !== 'ok') {
        new Notice(`撤销失败：${outcome.message}`);
        return;
      }
      this.state = setUndoResult(this.state, { commit: snapshot.commit, files: snapshot.files });
      this.render();
      new Notice(`已撤销 ${snapshot.commit}`);
    } catch (err: any) {
      new Notice(`撤销失败：${err.message}`);
    }
  }

  private async newConversation(): Promise<void> {
    if (this.sessionId) {
      try {
        // Ending is bookkeeping, not something the user asked to watch: the empty panel is the
        // feedback. A session that was only ever opened from the list has nothing to checkpoint,
        // and `endSession` treats that as a no-op rather than an error.
        await endSession(this.settings.serverUrl, this.settings.token, this.sessionId);
      } catch (err: any) {
        new Notice(`结束会话失败：${err.message}`);
      }
    }

    this.sessionId = null;
    this.sessionTitle = '';
    this.state = resetChatState();
    // A new conversation's first reply is new to the user, so it may animate again.
    this.panel.reset();
    this.render();
  }

  private async toggleSessions(): Promise<void> {
    this.sessionsOpen = !this.sessionsOpen;
    if (!this.drawerEl) return;
    this.drawerEl.classList.toggle('ark-sessions-open', this.sessionsOpen);
    if (this.sessionsOpen) await this.fillDrawer();
    else this.drawerEl.empty();
  }

  private async fillDrawer(): Promise<void> {
    const drawer = this.drawerEl;
    if (!drawer) return;
    drawer.empty();
    const problem = settingsProblem(this.settings);
    if (problem) {
      const empty = drawer.createDiv({ cls: 'ark-empty-state' });
      empty.createDiv({ cls: 'ark-empty-title', text: '还连不上服务器' });
      empty.createDiv({ cls: 'ark-empty-hint', text: problem });
      if (this.openSettings) {
        const action = empty.createEl('button', {
          cls: 'ark-empty-action',
          text: '打开设置',
          attr: { type: 'button' },
        });
        action.onclick = () => this.openSettings?.();
      }
      return;
    }
    drawer.createDiv({ cls: 'ark-sessions-note', text: '载入中…' });
    let rows: SessionSummary[];
    try {
      rows = await listSessions(this.settings.serverUrl, this.settings.token, 20);
    } catch (err: any) {
      drawer.empty();
      drawer.createDiv({ cls: 'ark-error-message', text: `读取会话失败：${err.message}` });
      return;
    }
    drawer.empty();
    if (rows.length === 0) {
      renderEmptyState(drawer, {
        title: '还没有会话',
        description: '发一条消息就会存成会话，下次可以接着聊。',
        actionLabel: '新建对话',
        onAction: () => {
          this.sessionsOpen = false;
          this.drawerEl?.classList.remove('ark-sessions-open');
          void this.newConversation();
        },
      });
      return;
    }
    rows.forEach((row) => drawer.appendChild(this.buildSessionRow(row)));
  }

  private buildSessionRow(row: SessionSummary): HTMLElement {
    const item = document.createElement('div');
    item.className = 'ark-session-row';
    if (row.session_id === this.sessionId) item.classList.add('ark-session-row-active');

    const main = item.createEl('button', {
      cls: 'ark-session-main',
      attr: { type: 'button', title: sessionAge(row) },
    });
    main.createDiv({ cls: 'ark-session-title', text: sessionTitle(row) });
    main.createDiv({ cls: 'ark-session-meta', text: sessionMeta(row) });
    main.onclick = () => void this.openSession(row.session_id);
    // The conversation that was open when the panel last closed. Marked, not replayed: opening it
    // is the user's call, and silently restoring it would look like a conversation that kept going.
    if (row.session_id !== this.sessionId && row.session_id === this.lastSessionId) {
      item.classList.add('ark-session-row-last');
      const tag = item.createSpan();
      renderStatusBadge(tag, { tone: 'neutral', label: '上次' });
    }

    const actions = item.createDiv({ cls: 'ark-session-actions' });
    const rename = actions.createEl('button', {
      cls: 'ark-icon-btn',
      attr: { type: 'button', 'aria-label': '重命名', title: '重命名' },
    });
    setIcon(rename, 'pencil');
    rename.onclick = () => this.startRename(item, row);

    const remove = actions.createEl('button', {
      cls: 'ark-icon-btn ark-icon-btn-danger',
      attr: { type: 'button', 'aria-label': '删除', title: '删除' },
    });
    setIcon(remove, 'trash-2');
    remove.onclick = () => void this.confirmDelete(item, row);
    return item;
  }

  private startRename(item: HTMLElement, row: SessionSummary): void {
    const titleEl = item.querySelector<HTMLElement>('.ark-session-title');
    if (!titleEl) return;
    const input = document.createElement('input');
    input.className = 'ark-session-rename';
    input.type = 'text';
    input.value = (row.title ?? '').trim();
    input.setAttribute('aria-label', '会话名称');
    titleEl.replaceWith(input);
    input.focus();
    input.select();

    let done = false;
    const commit = async (save: boolean): Promise<void> => {
      if (done) return;
      done = true;
      const title = input.value.trim();
      // Compared against the stored title, not the displayed one: an untitled row shows
      // 「未命名对话」, and typing that back should not freeze it as a user-written title.
      if (save && title !== '' && title !== (row.title ?? '').trim()) {
        try {
          const saved = await renameSession(
            this.settings.serverUrl,
            this.settings.token,
            row.session_id,
            title,
          );
          if (row.session_id === this.sessionId) {
            this.sessionTitle = saved;
            this.render();
            return;
          }
        } catch (err: any) {
          new Notice(`重命名失败：${err.message}`);
        }
      }
      await this.fillDrawer();
    };
    input.onkeydown = (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        void commit(true);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        void commit(false);
      }
    };
    input.onblur = () => void commit(true);
  }

  private async confirmDelete(item: HTMLElement, row: SessionSummary): Promise<void> {
    // Two clicks: deleting a conversation is one misclick away from a lost afternoon otherwise.
    if (item.dataset.confirmDelete !== '1') {
      item.dataset.confirmDelete = '1';
      const meta = item.querySelector<HTMLElement>('.ark-session-meta');
      if (meta) meta.setText('再点一次删除；轨迹会保留');
      return;
    }
    try {
      await deleteSession(this.settings.serverUrl, this.settings.token, row.session_id);
      if (row.session_id === this.sessionId) {
        this.sessionId = null;
        this.sessionTitle = '';
        this.state = resetChatState();
        this.panel.reset();
        this.sessionsOpen = false;
        this.render();
      } else {
        await this.fillDrawer();
      }
      new Notice('已删除会话（轨迹保留）');
    } catch (err: any) {
      new Notice(`删除失败：${err.message}`);
    }
  }

  private async openSession(sessionId: string): Promise<void> {
    try {
      const record = await loadSession(this.settings.serverUrl, this.settings.token, sessionId);
      this.sessionId = record.session_id;
      this.sessionTitle = record.title;
      this.state = restoreChatState(record);
      this.panel.reset();
      this.sessionsOpen = false;
      this.render();
    } catch (err: any) {
      new Notice(`打开会话失败：${err.message}`);
    }
  }

  private executeCurrentNoteCommand(command: CurrentNoteCommand): void {
    const file = this.app.workspace.getActiveFile();
    if (!file) {
      new Notice('先打开一篇笔记');
      return;
    }

    const prompt = generatePrompt(command, file.path);
    if (prompt && !this.state.streaming) {
      void this.sendMessage(prompt);
    }
  }

  private promptAskAboutNote(): void {
    const file = this.app.workspace.getActiveFile();
    if (!file) {
      new Notice('先打开一篇笔记');
      return;
    }

    const textarea = this.inputEl ?? this.root.querySelector<HTMLTextAreaElement>('.ark-input');
    if (textarea) {
      // Pre-fill with template, user types their question at the start
      textarea.value = ` (regarding ${file.path})`;
      textarea.focus();
      textarea.setSelectionRange(0, 0);
    }
  }

  private openNote(path: string): void {
    const file = this.app.vault.getAbstractFileByPath(path);
    if (file instanceof TFile) void this.app.workspace.getLeaf(false).openFile(file);
  }
}

