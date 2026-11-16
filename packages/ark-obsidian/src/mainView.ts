import { ItemView, setIcon, type WorkspaceLeaf } from 'obsidian';
import type ArkPlugin from './main';
import { ChatView } from './chatView';
import { HistoryView } from './historyView';
import { MemoryView } from './memoryView';
import { renderSettingsPanel } from './panels/settingsPanel';

export const ARK_MAIN_VIEW_TYPE = 'ark-main-view';

type TabId = 'chat' | 'history' | 'memory' | 'settings';

export class ArkMainView extends ItemView {
  private currentTab: TabId = 'chat';
  private readonly chat: ChatView;
  private readonly history: HistoryView;
  private readonly memory: MemoryView;

  constructor(
    leaf: WorkspaceLeaf,
    private readonly plugin: ArkPlugin,
  ) {
    super(leaf);
    const getClient = () => plugin.mcp();
    const getSettings = () => plugin.settings;
    this.chat = new ChatView(
      leaf,
      getClient,
      getSettings,
      () => this.switchTab('settings'),
      (sessionId) => plugin.rememberSession(sessionId),
    );
    this.history = new HistoryView(leaf, getClient, getSettings);
    this.memory = new MemoryView(leaf, getClient, getSettings);
  }

  get chatView(): ChatView {
    return this.chat;
  }

  getViewType(): string {
    return ARK_MAIN_VIEW_TYPE;
  }

  getDisplayText(): string {
    return 'Ark';
  }

  getIcon(): string {
    return 'sparkles';
  }

  async onOpen(): Promise<void> {
    this.render();
  }

  async onClose(): Promise<void> {
    // Cleanup if needed
  }

  switchTab(tab: TabId): void {
    this.currentTab = tab;
    this.render();
  }

  private render(): void {
    const container = this.containerEl.children[1];
    container.empty();
    container.addClass('ark-main-container');

    this.renderNav(container);
    this.renderCurrentTab(container);
  }

  private renderNav(container: Element): void {
    const nav = container.createDiv({ cls: 'ark-nav' });

    const tabs: Array<{ id: TabId; icon: string; label: string }> = [
      { id: 'chat', icon: 'message-square', label: '对话' },
      { id: 'history', icon: 'history', label: '历史' },
      { id: 'memory', icon: 'brain', label: '记忆' },
      { id: 'settings', icon: 'settings', label: '设置' },
    ];

    tabs.forEach((tab) => {
      const active = tab.id === this.currentTab;
      const btn = nav.createEl('button', {
        cls: ['ark-nav-btn', active ? 'ark-nav-btn-active' : ''].filter(Boolean),
        attr: { type: 'button', 'aria-current': active ? 'page' : 'false' },
      });
      // Emoji rendered differently in every OS and read out as words by screen readers; the
      // lucide glyphs Obsidian ships match the rest of the app.
      setIcon(btn.createSpan({ cls: 'ark-nav-icon' }), tab.icon);
      btn.createSpan({ text: tab.label });
      btn.addEventListener('click', () => this.switchTab(tab.id));
    });
  }

  private renderCurrentTab(container: Element): void {
    const content = container.createDiv({ cls: 'ark-content' });

    switch (this.currentTab) {
      case 'chat':
        this.chat.host = content;
        void this.chat.onOpen();
        break;
      case 'history':
        this.history.host = content;
        void this.history.onOpen();
        break;
      case 'memory':
        this.memory.host = content;
        void this.memory.onOpen();
        break;
      case 'settings':
        renderSettingsPanel(content, this.plugin);
        break;
    }
  }
}
