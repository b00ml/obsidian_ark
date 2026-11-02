import { Notice, Plugin, PluginSettingTab, Setting, type App } from 'obsidian';
import { HISTORY_VIEW_TYPE, HistoryView } from './historyView';
import { ArkMcpClient } from './mcpClient';
import { type ArkSettings, TOKEN_SYNC_NOTICE, connectionProblem, mergeSettings } from './settings';

export default class ArkPlugin extends Plugin {
  declare settings: ArkSettings;
  private client: ArkMcpClient | null = null;

  async onload(): Promise<void> {
    this.settings = mergeSettings(await this.loadData());
    this.registerView(HISTORY_VIEW_TYPE, (leaf) => new HistoryView(leaf, () => this.mcp(), () => this.settings));
    this.addRibbonIcon('history', 'Ark history', () => void this.openHistory());
    this.addCommand({ id: 'open-history', name: 'Open Ark history', callback: () => void this.openHistory() });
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

  private async openHistory(): Promise<void> {
    const existing = this.app.workspace.getLeavesOfType(HISTORY_VIEW_TYPE)[0];
    const leaf = existing ?? this.app.workspace.getRightLeaf(false);
    if (!leaf) return;
    await leaf.setViewState({ type: HISTORY_VIEW_TYPE, active: true });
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
