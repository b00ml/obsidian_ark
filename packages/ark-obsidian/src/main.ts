import { Notice, Plugin, PluginSettingTab, Setting, type App } from 'obsidian';
import { CHAT_VIEW_TYPE, ChatView } from './chatView';
import { HISTORY_VIEW_TYPE, HistoryView } from './historyView';
import { ArkMcpClient } from './mcpClient';
import { MEMORY_VIEW_TYPE, MemoryView } from './memoryView';
import { type ArkSettings, TOKEN_SYNC_NOTICE, connectionProblem, mergeSettings } from './settings';
import { generatePrompt } from './currentNoteCommands';

export default class ArkPlugin extends Plugin {
  declare settings: ArkSettings;
  private client: ArkMcpClient | null = null;

  async onload(): Promise<void> {
    this.settings = mergeSettings(await this.loadData());
    this.registerView(CHAT_VIEW_TYPE, (leaf) => new ChatView(leaf, () => this.mcp(), () => this.settings));
    this.registerView(HISTORY_VIEW_TYPE, (leaf) => new HistoryView(leaf, () => this.mcp(), () => this.settings));
    this.registerView(MEMORY_VIEW_TYPE, (leaf) => new MemoryView(leaf, () => this.mcp(), () => this.settings));
    this.addRibbonIcon('message-square', 'Ark chat', () => void this.openChat());
    this.addCommand({ id: 'open-chat', name: 'Open Ark chat', callback: () => void this.openChat() });
    this.addCommand({ id: 'summarize-current-note', name: 'Summarize this note', callback: () => void this.summarizeCurrentNote() });
    this.addCommand({ id: 'organize-current-note', name: 'Organize this note', callback: () => void this.organizeCurrentNote() });
    this.addCommand({ id: 'ask-about-current-note', name: 'Ask about this note', callback: () => void this.askAboutCurrentNote() });
    this.addRibbonIcon('history', 'Ark history', () => void this.openHistory());
    this.addCommand({ id: 'open-history', name: 'Open Ark history', callback: () => void this.openHistory() });
    this.addRibbonIcon('brain', 'Ark memory', () => void this.openMemory());
    this.addCommand({ id: 'open-memory', name: 'Open Ark memory', callback: () => void this.openMemory() });
    this.addSettingTab(new ArkSettingTab(this.app, this));
  }

  async onunload(): Promise<void> {
    await this.client?.close();
  }

  /** The MCP client for the current settings; rebuilt after the settings change. */
  mcp(): ArkMcpClient {
    this.client ??= new ArkMcpClient(this.settings);
    return this.client;
  }

  async saveSettings(): Promise<void> {
    await this.saveData(this.settings);
    await this.client?.close();
    this.client = null;
  }

  private async openChat(): Promise<void> {
    await this.openView(CHAT_VIEW_TYPE);
  }

  private async summarizeCurrentNote(): Promise<void> {
    await this.executeCurrentNoteCommand('summarize');
  }

  private async organizeCurrentNote(): Promise<void> {
    await this.executeCurrentNoteCommand('organize');
  }

  private async askAboutCurrentNote(): Promise<void> {
    const file = this.app.workspace.getActiveFile();
    if (!file) {
      new Notice('No active note');
      return;
    }

    const chatView = await this.getChatView();
    if (chatView) {
      // For ask command, we need to get the chat view to pre-fill the input
      chatView.prefillAskPrompt(file.path);
    }
  }

  private async executeCurrentNoteCommand(command: 'summarize' | 'organize'): Promise<void> {
    const file = this.app.workspace.getActiveFile();
    if (!file) {
      new Notice('No active note');
      return;
    }

    const prompt = generatePrompt(command, file.path);
    if (!prompt) {
      return;
    }

    const chatView = await this.getChatView();
    if (chatView) {
      chatView.sendUserMessage(prompt);
    }
  }

  private async getChatView(): Promise<ChatView | null> {
    await this.openChat();
    const leaf = this.app.workspace.getLeavesOfType(CHAT_VIEW_TYPE)[0];
    return leaf?.view instanceof ChatView ? leaf.view : null;
  }

  private async openHistory(): Promise<void> {
    await this.openView(HISTORY_VIEW_TYPE);
  }

  private async openMemory(): Promise<void> {
    await this.openView(MEMORY_VIEW_TYPE);
  }

  private async openView(type: string): Promise<void> {
    const existing = this.app.workspace.getLeavesOfType(type)[0];
    const leaf = existing ?? this.app.workspace.getRightLeaf(false);
    if (!leaf) return;
    await leaf.setViewState({ type, active: true });
    await this.app.workspace.revealLeaf(leaf);
  }
}

class ArkSettingTab extends PluginSettingTab {
  constructor(
    app: App,
    private readonly plugin: ArkPlugin,
  ) {
    super(app, plugin);
  }

  display(): void {
    const { containerEl } = this;
    containerEl.empty();

    new Setting(containerEl)
      .setName('ark serve address')
      .setDesc('Where ark serve listens, for example http://127.0.0.1:8650.')
      .addText((text) =>
        text.setValue(this.plugin.settings.serverUrl).onChange(async (value) => {
          this.plugin.settings.serverUrl = value;
          await this.plugin.saveSettings();
        }),
      );

    new Setting(containerEl)
      .setName('Token')
      .setDesc(TOKEN_SYNC_NOTICE)
      .addText((text) => {
        text.inputEl.type = 'password';
        text.setValue(this.plugin.settings.token).onChange(async (value) => {
          this.plugin.settings.token = value;
          await this.plugin.saveSettings();
        });
      });

    new Setting(containerEl).setName('Test connection').addButton((button) =>
      button.setButtonText('Test').onClick(async () => {
        try {
          const result = await this.plugin.mcp().history({ limit: 1 });
          new Notice(result.isError ? `ark serve answered with an error: ${result.text}` : 'Connected to ark serve.');
        } catch (error) {
          new Notice(connectionProblem(error, this.plugin.settings));
        }
      }),
    );
  }
}
