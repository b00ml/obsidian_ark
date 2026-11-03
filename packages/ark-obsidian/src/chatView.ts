import { ItemView, MarkdownRenderer, Notice, TFile, type WorkspaceLeaf } from 'obsidian';
import type { ArkMcpClient } from './mcpClient';
import {
  type ChatState,
  type PendingAction,
  type ToolCall,
  addUserMessage,
  applyEvent,
  initialChatState,
  resetChatState,
  setUndoResult,
  startStreaming,
  stopStreaming,
  toggleToolCall as toggleToolCallInState,
  updateActionState,
} from './chatModel';
import {
  type SSEEvent,
  endSession,
  parseSSE,
  sendActionDecision,
  sendChatRequest,
} from './chatClient';
import type { ArkSettings } from './settings';
import { settingsProblem } from './settings';
import { generatePrompt, type CurrentNoteCommand } from './currentNoteCommands';
import { parseUndoResult } from './undoResultParser';
import { ChatPanel, isAssistantMessage, shouldAnimate } from './chatPanel';
import { linkifyNotePaths } from './markdownRender';
import { planStreamAction } from './streamUpdate';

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
  private abortController: AbortController | null = null;

  private messagesEl: HTMLElement | null = null;
  private inputEl: HTMLTextAreaElement | null = null;
  private sendBtnEl: HTMLButtonElement | null = null;
  private undoBtnEl: HTMLButtonElement | null = null;

  private readonly panel = new ChatPanel({
    renderMarkdown: (container, markdown) => void this.renderMarkdown(container, markdown),
    linkify: (container) => this.linkify(container),
    toggleToolCall: (callId) => this.toggleToolCall(callId),
  });

  /** Rendered HTML per markdown source, so a rebuild does not blank replies already on screen. */
  private readonly htmlCache = new Map<string, string>();

  constructor(
    leaf: WorkspaceLeaf,
    private readonly getClient: () => ArkMcpClient,
    private readonly getSettings: () => ArkSettings,
  ) {
    super(leaf);
    this.state = initialChatState();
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
  }

  /** Send a user message programmatically (called from commands). */
  sendUserMessage(content: string): void {
    if (content && !this.state.streaming) {
      void this.sendMessage(content);
    }
  }

  /** Pre-fill the input with an ask prompt template (called from commands). */
  prefillAskPrompt(notePath: string): void {
    const textarea = this.inputEl ?? this.root.querySelector<HTMLTextAreaElement>('.ark-input');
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

    // Toolbar
    const toolbar = containerEl.createDiv({ cls: 'ark-chat-toolbar' });
    toolbar.createEl('button', { text: '总结这篇笔记', cls: 'ark-btn ark-btn-secondary' }).onclick = () => this.executeCurrentNoteCommand('summarize');
    toolbar.createEl('button', { text: '整理这篇笔记', cls: 'ark-btn ark-btn-secondary' }).onclick = () => this.executeCurrentNoteCommand('organize');
    toolbar.createEl('button', { text: '询问这篇笔记', cls: 'ark-btn ark-btn-secondary' }).onclick = () => this.promptAskAboutNote();
    toolbar.createEl('button', { text: '停止', cls: 'ark-btn ark-btn-secondary' }).onclick = () => this.stop();
    this.undoBtnEl = toolbar.createEl('button', { text: '撤销本轮', cls: 'ark-btn ark-btn-secondary' });
    this.undoBtnEl.onclick = () => void this.undo();
    toolbar.createEl('button', { text: '新对话', cls: 'ark-btn ark-btn-secondary' }).onclick = () => this.newConversation();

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
        text: `Undone: ${this.state.undoResult.commit} (${this.state.undoResult.files} files)`,
      });
    }
    if (this.state.error) this.renderError(messagesEl, this.state.error);

    // Composer
    const inputContainer = containerEl.createDiv({ cls: 'ark-input-area' });
    const textarea = (this.inputEl = inputContainer.createEl('textarea', {
      cls: 'ark-input',
      placeholder: '输入消息...',
    }));
    const sendBtn = (this.sendBtnEl = inputContainer.createEl('button', { text: '发送', cls: 'ark-send-btn' }));
    const send = () => {
      const text = textarea.value.trim();
      if (text && !this.state.streaming) {
        textarea.value = '';
        void this.sendMessage(text);
      }
    };
    sendBtn.onclick = send;
    textarea.onkeydown = (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        send();
      }
    };

    this.syncToolbar();
    this.syncInputState();
    this.scrollToBottom();
  }

  private syncInputState(): void {
    if (this.inputEl) this.inputEl.disabled = this.state.streaming;
    if (this.sendBtnEl) this.sendBtnEl.disabled = this.state.streaming;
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
    const card = container.createDiv({ cls: `ark-pending-action ark-pending-action-${action.state}` });
    card.createDiv({ cls: 'ark-pending-action-tool', text: `确认：${action.tool}` });
    card.createDiv({ cls: 'ark-pending-action-args', text: action.arguments });

    if (action.state === 'pending') {
      const buttons = card.createDiv({ cls: 'ark-pending-action-buttons' });
      buttons.createEl('button', { text: '批准', cls: 'mod-cta' }).onclick = () => void this.approveAction(action.action_id);
      buttons.createEl('button', { text: '拒绝' }).onclick = () => void this.rejectAction(action.action_id);
    } else {
      card.createDiv({ cls: 'ark-pending-action-status', text: action.state });
    }
  }

  private renderError(container: HTMLElement, error: { code: string; message: string }): void {
    const errorEl = container.createDiv({ cls: 'ark-error' });
    const errorClass = ['budget', 'model', 'configuration'].includes(error.code) ? 'ark-error-config' : 'ark-error-runtime';
    errorEl.addClass(errorClass);
    errorEl.createDiv({ cls: 'ark-error-code', text: error.code });
    errorEl.createDiv({ cls: 'ark-error-message', text: error.message });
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
      const request = {
        model: this.settings.model || 'deepseek-flash',
        messages: this.state.messages.map((m) => ({ role: m.role, content: m.content })),
        stream: true as const,
        ark: this.sessionId ? { session_id: this.sessionId } : undefined,
      };

      const stream = await sendChatRequest(
        this.settings.serverUrl,
        this.settings.token,
        request,
        this.abortController.signal
      );

      await this.processStream(stream);
    } catch (err: any) {
      if (err.name !== 'AbortError') new Notice(`Error: ${err.message}`);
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

      default:
        return;
    }
  }

  /** Close out a turn: stop streaming, re-enable the composer, render the reply as markdown. */
  private finishTurn(): void {
    this.state = stopStreaming(this.state);
    this.panel.finishTurn();
    this.syncInputState();
    this.syncToolbar();
    this.scrollToBottom();
  }

  private async approveAction(actionId: string): Promise<void> {
    try {
      this.state = updateActionState(this.state, 'approved');
      this.render();

      const stream = await sendActionDecision(
        this.settings.serverUrl,
        this.settings.token,
        actionId,
        'approve'
      );
      await this.processStream(stream);
    } catch (err: any) {
      if (err.message.includes('409')) {
        this.state = updateActionState(this.state, 'expired');
        this.render();
      }
      new Notice(`Error: ${err.message}`);
    }
  }

  private async rejectAction(actionId: string): Promise<void> {
    try {
      this.state = updateActionState(this.state, 'rejected');
      this.render();

      const stream = await sendActionDecision(
        this.settings.serverUrl,
        this.settings.token,
        actionId,
        'reject'
      );
      await this.processStream(stream);
    } catch (err: any) {
      if (err.message.includes('409')) {
        this.state = updateActionState(this.state, 'expired');
        this.render();
      }
      new Notice(`Error: ${err.message}`);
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

    try {
      const outcome = parseUndoResult(await this.mcpClient.undo({ commit: snapshot.commit }));
      if (outcome.kind !== 'ok') {
        new Notice(`Undo failed: ${outcome.message}`);
        return;
      }
      this.state = setUndoResult(this.state, { commit: snapshot.commit, files: snapshot.files });
      this.render();
      new Notice(`Undone: ${snapshot.commit}`);
    } catch (err: any) {
      new Notice(`Undo failed: ${err.message}`);
    }
  }

  private async newConversation(): Promise<void> {
    if (this.sessionId) {
      try {
        const result = await endSession(this.settings.serverUrl, this.settings.token, this.sessionId);
        new Notice(result.status);
      } catch (err: any) {
        new Notice(`Error ending session: ${err.message}`);
      }
    }

    this.sessionId = null;
    this.state = resetChatState();
    // A new conversation's first reply is new to the user, so it may animate again.
    this.panel.reset();
    this.render();
  }

  private executeCurrentNoteCommand(command: CurrentNoteCommand): void {
    const file = this.app.workspace.getActiveFile();
    if (!file) {
      new Notice('No active note');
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
      new Notice('No active note');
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

