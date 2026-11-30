import { ItemView, setIcon, type EventRef, type WorkspaceLeaf } from 'obsidian';
import { applyTheme as applyThemeToElement } from '../../ark-ui/src/index';
import type ArkPlugin from './main';
import { renameMigration } from './annotationLocate';
import { AnnotationsView } from './annotationsView';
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
  private readonly annotations: AnnotationsView;
  private disposePluginView?: () => void;
  private unsubscribePlugins?: () => void;
  private annotationEvents: EventRef[] = [];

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
      // The workbench focus reports this note's unresolved remark count, read from the same
      // cache the 批注 tab's badge paints from, so the two can never disagree.
      () => plugin.annotationCounts.countFor(this.app.workspace.getActiveFile()?.path ?? null),
    );
    this.history = new HistoryView(leaf, getClient, getSettings);
    this.memory = new MemoryView(leaf, getClient, getSettings);
    this.annotations = new AnnotationsView(
      { workspace: this.app.workspace },
      getSettings,
      undefined,
      plugin.annotationCounts,
    );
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
    // The `批注` tab follows whichever note is in front, in Obsidian's own events rather than by
    // polling: opening another note (or renaming this one) reloads that note's review remarks.
    // The tallies are refreshed even when another tab is showing, because the next chat request
    // reports this note's open-remark count whether or not the writer ever opened `批注`.
    this.annotationEvents = [
      this.app.workspace.on('file-open', () => void this.reloadAnnotationsIfVisible()),
      this.app.workspace.on('active-leaf-change', () => void this.reloadAnnotationsIfVisible()),
      this.app.vault.on('rename', (file, oldPath) => void this.carryAnnotations(file, oldPath)),
    ];
    this.render();
    void this.annotations.refreshCounts();
    void this.plugin.pluginViews.refresh();
  }

  /**
   * Obsidian moved a note in its own file tree: make its annotations follow.
   *
   * The rename has already happened by the time this runs, so the server is told the two paths
   * rather than asked to derive one. Only a moved `.md` file matters — folders, attachments and
   * case-only renames carry no annotations (`renameMigration` decides, and returns null for
   * those) — and the tab reloads afterwards so a badge or a list never keeps the old path.
   */
  private async carryAnnotations(
    file: { path: string; extension?: string | null },
    oldPath: string,
  ): Promise<void> {
    const rename = renameMigration(file, oldPath);
    if (rename === null) {
      void this.reloadAnnotationsIfVisible();
      return;
    }
    await this.annotations.migrate(rename.fromPath, rename.toPath);
    void this.reloadAnnotationsIfVisible();
  }

  async onClose(): Promise<void> {
    await this.chat.onClose();
    for (const ref of this.annotationEvents) this.app.workspace.offref(ref);
    this.annotationEvents = [];
    this.disposePluginView?.();
    this.disposePluginView = undefined;
    this.unsubscribePlugins?.();
    this.unsubscribePlugins = undefined;
  }

  /** Only the visible tab reloads: an annotation request per note switch is already enough. */
  private async reloadAnnotationsIfVisible(): Promise<void> {
    if (this.currentTab === 'annotations') await this.annotations.onActiveNoteChanged();
    else {
      // The list is not on screen, but the tally the next request carries still has to be this
      // note's — the badge is painted from the same cache.
      void this.annotations.refreshCounts();
      this.renderNav(this.containerEl.children[1]);
    }
  }

  /**
   * Reload the `批注` tab's list because something changed it — a remark was just stored from
   * the selection bar, or an agent turn resolved some. Unlike the note-switch path this runs
   * even when another tab is showing: the badge has to be right when the writer switches back.
   */
  reloadAnnotations(): void {
    void this.annotations.onActiveNoteChanged().then(() => {
      if (this.currentTab !== 'annotations') this.renderNav(this.containerEl.children[1]);
    });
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
      { id: 'annotations', icon: 'message-square-quote', label: '批注' },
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
      // The 批注 tab carries this note's unresolved count, the one number a reviewer needs at a
      // glance without opening the tab.
      if (tab.id === 'annotations') {
        const count = this.annotations.openCount();
        if (count > 0) btn.createSpan({ cls: 'ark-nav-badge', text: String(count) });
      }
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
      case 'annotations':
        this.annotations.host = content;
        void this.annotations.onOpen();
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
