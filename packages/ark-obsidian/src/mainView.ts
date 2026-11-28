import { ItemView, setIcon, type WorkspaceLeaf } from 'obsidian';
import { applyTheme as applyThemeToElement } from '../../ark-ui/src/index';
import type ArkPlugin from './main';
import { ChatView } from './chatView';
import { HistoryView } from './historyView';
import { MemoryView } from './memoryView';
import { renderSettingsPanel } from './panels/settingsPanel';

export const ARK_MAIN_VIEW_TYPE = 'ark-main-view';

type TabId = string;

export class ArkMainView extends ItemView {
  private currentTab: TabId = 'chat';
  private readonly chat: ChatView;
  private readonly history: HistoryView;
  private readonly memory: MemoryView;
  private disposePluginView?: () => void;
  private unsubscribePlugins?: () => void;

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
    // Plugin views offer item cards to the composer; the chat shell keeps them until the next send.
    this.plugin.pluginViews.onAttachToChat = (item) => this.chat.attachToChat(item);
    this.unsubscribePlugins = this.plugin.pluginViews.subscribe(() => {
      if (this.currentTab.startsWith('plugin:')) {
        if (!this.plugin.pluginViews.views.some(v => v.id === this.currentTab)) this.currentTab = 'chat';
        this.render();
      } else {
        this.renderNav(this.containerEl.children[1]);
      }
    });
    this.render();
    void this.plugin.pluginViews.refresh();
  }

  async onClose(): Promise<void> {
    await this.chat.onClose();
    this.disposePluginView?.();
    this.disposePluginView = undefined;
    this.unsubscribePlugins?.();
    this.unsubscribePlugins = undefined;
  }

  switchTab(tab: TabId): void {
    if (tab === this.currentTab) return;
    if (this.currentTab === 'chat') void this.chat.onClose();
    this.currentTab = tab;
    this.render();
  }

  /** Apply the settings' theme preset + accent onto this view's root container. */
  applyTheme(): void {
    applyThemeToElement(this.containerEl.children[1], {
      preset: this.plugin.settings.themePreset,
      accent: this.plugin.settings.accentColor || null,
    });
  }

  private render(): void {
    this.disposePluginView?.();
    this.disposePluginView = undefined;
    const container = this.containerEl.children[1];
    container.empty();
    container.addClass('ark-main-container');
    this.applyTheme();

    this.renderNav(container);
    this.renderCurrentTab(container);
  }

  private renderNav(container: Element): void {
    const nav = container.querySelector('.ark-nav') ?? container.createDiv({ cls: 'ark-nav' });
    nav.empty();

    const tabs: Array<{ id: TabId; icon: string; label: string }> = [
      { id: 'chat', icon: 'message-square', label: '对话' },
      { id: 'history', icon: 'history', label: '历史' },
      { id: 'memory', icon: 'brain', label: '记忆' },
      ...this.plugin.pluginViews.views,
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
      default:
        // Plugin views are documents that grow with their content; the shell's flex column is
        // built for the chat panel's internal scroll and would clip them (ticket 07).
        content.addClass('ark-content-scroll');
        this.disposePluginView = this.plugin.pluginViews.views.find(v => v.id === this.currentTab)?.mount(content) || undefined;
    }
  }
}
