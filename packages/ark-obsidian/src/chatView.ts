import { ItemView, Notice, type TFile, type WorkspaceLeaf } from 'obsidian';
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
  toggleToolCall,
  updateActionState,
} from './chatModel';
import {
  type ChatMessage,
  type SSEEvent,
  endSession,
  parseSSE,
  sendActionDecision,
  sendChatRequest,
} from './chatClient';
import { recognizeNotePaths, type TextSegment } from './notePath';
import type { ArkSettings } from './settings';
import { connectionProblem } from './settings';
import { generatePrompt, type CurrentNoteCommand } from './currentNoteCommands';

export const CHAT_VIEW_TYPE = 'ark-chat';

export class ChatView extends ItemView {
  private state: ChatState;
  private sessionId: string | null = null;
  private abortController: AbortController | null = null;

  constructor(
    leaf: WorkspaceLeaf,
    private readonly getClient: () => ArkMcpClient,
    private readonly getSettings: () => ArkSettings,
  ) {
    super(leaf);
    this.state = initialChatState();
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

  /**
   * Send a user message programmatically (called from commands).
   */
  sendUserMessage(content: string): void {
    if (content && !this.state.streaming) {
      void this.sendMessage(content);
    }
  }

  /**
   * Pre-fill the input with an ask prompt template (called from commands).
   */
  prefillAskPrompt(notePath: string): void {
    const textarea = this.containerEl.querySelector<HTMLTextAreaElement>('.ark-chat-input');
    if (textarea) {
      textarea.value = ` (regarding ${notePath})`;
      textarea.focus();
      textarea.setSelectionRange(0, 0);
    }
  }

  private render(): void {
    const { containerEl } = this;
    containerEl.empty();
    containerEl.addClass('ark-chat-view');

    // Toolbar
    const toolbar = containerEl.createDiv({ cls: 'ark-chat-toolbar' });
    toolbar.createEl('button', { text: 'Summarize this note' }).onclick = () => this.executeCurrentNoteCommand('summarize');
    toolbar.createEl('button', { text: 'Organize this note' }).onclick = () => this.executeCurrentNoteCommand('organize');
    toolbar.createEl('button', { text: 'Ask about this note' }).onclick = () => this.promptAskAboutNote();
    toolbar.createEl('button', { text: 'Stop' }).onclick = () => this.stop();
    if (this.state.lastSnapshot) {
      toolbar.createEl('button', { text: '撤销本轮' }).onclick = () => this.undo();
    }
    toolbar.createEl('button', { text: 'New conversation' }).onclick = () => this.newConversation();

    // Messages
    const messagesEl = containerEl.createDiv({ cls: 'ark-chat-messages' });
    for (const msg of this.state.messages) {
      this.renderMessage(messagesEl, msg);
    }

    // Pending action card
    if (this.state.pendingAction) {
      this.renderPendingAction(messagesEl, this.state.pendingAction);
    }

    // Undo result
    if (this.state.undoResult) {
      messagesEl.createDiv({ cls: 'ark-undo-result', text: `Undone: ${this.state.undoResult.commit} (${this.state.undoResult.files} files)` });
    }

    // Error
    if (this.state.error) {
      this.renderError(messagesEl, this.state.error);
    }

    // Input
    const inputContainer = containerEl.createDiv({ cls: 'ark-chat-input-container' });
    const textarea = inputContainer.createEl('textarea', { cls: 'ark-chat-input', placeholder: 'Type a message...' });
    const sendBtn = inputContainer.createEl('button', { text: 'Send' });
    const send = () => {
      const text = textarea.value.trim();
      if (text && !this.state.streaming) {
        this.sendMessage(text);
        textarea.value = '';
      }
    };
    sendBtn.onclick = send;
    textarea.onkeydown = (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        send();
      }
    };

    if (this.state.streaming) {
      textarea.disabled = true;
      sendBtn.disabled = true;
    }
  }

  private renderMessage(container: HTMLElement, msg: ChatMessage | any): void {
    const msgEl = container.createDiv({ cls: `ark-chat-message ark-chat-message-${msg.role}` });

    if (msg.role === 'assistant' && 'toolCalls' in msg) {
      // Render content with note path links
      const contentEl = msgEl.createDiv({ cls: 'ark-chat-message-content' });
      this.renderTextWithLinks(contentEl, msg.content);

      // Render tool calls
      if (msg.toolCalls && msg.toolCalls.length > 0) {
        for (const tc of msg.toolCalls) {
          this.renderToolCall(msgEl, tc);
        }
      }
    } else {
      msgEl.createDiv({ cls: 'ark-chat-message-content', text: msg.content });
    }
  }

  private renderTextWithLinks(container: HTMLElement, text: string): void {
    const files = this.app.vault.getMarkdownFiles().map((f) => f.path);
    const segments = recognizeNotePaths(text, files);

    for (const seg of segments) {
      if (seg.path) {
        const link = container.createEl('a', { text: seg.text, cls: 'ark-note-link' });
        link.onclick = (e) => {
          e.preventDefault();
          this.openNote(seg.path!);
        };
      } else {
        container.appendText(seg.text);
      }
    }
  }

  private renderToolCall(container: HTMLElement, tc: ToolCall): void {
    const tcEl = container.createDiv({ cls: 'ark-tool-call' });
    const header = tcEl.createDiv({ cls: 'ark-tool-call-header' });
    header.createSpan({ text: `${tc.tool}` });
    header.createSpan({ text: tc.expanded ? '▼' : '▶', cls: 'ark-tool-call-toggle' });
    header.onclick = () => {
      this.state = toggleToolCall(this.state, tc.call_id);
      this.render();
    };

    if (tc.expanded) {
      tcEl.createDiv({ cls: 'ark-tool-call-args', text: tc.arguments });
      if (tc.result) {
        const resultCls = tc.result.ok ? 'ark-tool-result-ok' : 'ark-tool-result-error';
        const resultEl = tcEl.createDiv({ cls: `ark-tool-result ${resultCls}` });
        this.renderTextWithLinks(resultEl, tc.result.result);
      }
    }
  }

  private renderPendingAction(container: HTMLElement, action: PendingAction): void {
    const card = container.createDiv({ cls: `ark-pending-action ark-pending-action-${action.state}` });
    card.createDiv({ cls: 'ark-pending-action-tool', text: `Confirmation: ${action.tool}` });
    card.createDiv({ cls: 'ark-pending-action-args', text: action.arguments });

    if (action.state === 'pending') {
      const buttons = card.createDiv({ cls: 'ark-pending-action-buttons' });
      buttons.createEl('button', { text: 'Approve', cls: 'mod-cta' }).onclick = () => this.approveAction(action.action_id);
      buttons.createEl('button', { text: 'Reject' }).onclick = () => this.rejectAction(action.action_id);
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
    const problem = connectionProblem(this.settings);
    if (problem) {
      new Notice(problem);
      return;
    }

    this.state = addUserMessage(this.state, content);
    this.state = startStreaming(this.state);
    this.render();

    try {
      this.abortController = new AbortController();
      const request = {
        messages: this.state.messages.map((m) => ({
          role: m.role,
          content: 'content' in m ? m.content : m.content,
        })),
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
      if (err.name === 'AbortError') {
        this.state = stopStreaming(this.state);
      } else {
        new Notice(`Error: ${err.message}`);
        this.state = stopStreaming(this.state);
      }
      this.render();
    }
  }

  private async processStream(stream: ReadableStream<Uint8Array>): Promise<void> {
    for await (const event of parseSSE(stream)) {
      if (event.type === 'ark.session') {
        this.sessionId = event.session_id;
      }
      this.state = applyEvent(this.state, event);
      this.render();
    }
    this.state = stopStreaming(this.state);
    this.render();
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
    if (!this.state.lastSnapshot) return;

    try {
      const result = await this.mcpClient.undo({ commit: this.state.lastSnapshot.commit });
      const parsed = JSON.parse(result);
      this.state = setUndoResult(this.state, {
        commit: this.state.lastSnapshot.commit,
        files: this.state.lastSnapshot.files,
      });
      this.render();
      new Notice(`Undone: ${this.state.lastSnapshot.commit}`);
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

    const textarea = this.containerEl.querySelector<HTMLTextAreaElement>('.ark-chat-input');
    if (textarea) {
      // Pre-fill with template, user types their question at the start
      textarea.value = ` (regarding ${file.path})`;
      textarea.focus();
      textarea.setSelectionRange(0, 0);
    }
  }

  private openNote(path: string): void {
    const file = this.app.vault.getAbstractFileByPath(path);
    if (file instanceof this.app.vault.adapter.constructor) {
      this.app.workspace.getLeaf(false).openFile(file as TFile);
    }
  }
}
