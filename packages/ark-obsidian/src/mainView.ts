import { ItemView, setIcon, type EventRef, type WorkspaceLeaf } from 'obsidian';
import { applyTheme as applyThemeToElement } from '../../ark-ui/src/index';
import type ArkPlugin from './main';
import { AnnotationEditorSync } from './annotationEditorHost';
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
  /** Stand-in for a plugin built without an editor layer (a test double, a future shell). */
  private fallbackEditorSync: AnnotationEditorSync | null = null;
  /** What `onOpen` wired the underline click into; cleared by `onClose`. */
  private openedEditorSync: AnnotationEditorSync | null = null;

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
      // A turn that committed a snapshot, or that the panel asked for as a revision, may have
      // resolved remarks: the tab's list and the editor underlines are stale until they reload.
      () => this.reloadAnnotations(),
    );
    this.history = new HistoryView(leaf, getClient, getSettings);
    this.memory = new MemoryView(leaf, getClient, getSettings);
    this.annotations = new AnnotationsView(
      // The whole `App`, not a `{ workspace }` slice: the `+ 整页` prompt builds an Obsidian
      // `Modal`, and `Modal`'s own machinery reaches for `app.vault` / layout readiness. A sliced
      // object made `new Modal(app)` throw inside `open()`, which the caller swallowed — so the
      // button looked dead.
      this.app,
      getSettings,
      undefined,
      plugin.annotationCounts,
    );
    // A card's `定位` and the editor underlines are two halves of one loop: the card asks the
    // editor to select the passage, the underline asks the panel to show the card. Both go through
    // the plugin's one `AnnotationEditorSync`, so neither half needs its own copy of the rules.
    this.annotations.onLocate = (annotation) => this.editorSync().locate(annotation);
    // The tab's list is what drives the editor underlines: one load per note, read by both.
    this.annotations.onLoaded = (notePath, annotations) =>
      this.editorSync().adopt(notePath, annotations);
    // `一键交给 Agent 改稿` / `单条让 Agent 改`: the panel knows which remarks, the chat knows how to
    // reach a conversation. Switching the tab is part of the intent — the user asked for a turn,
    // and a turn they cannot see is a turn they cannot judge.
    this.annotations.onRevise = (request) => {
      this.switchTab('chat');
      this.chat.startReviseTurn(request);
    };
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

  /**
   * The editor side of the annotation loop.
   *
   * Normally the plugin's one instance, shared with the registered CM6 extension. A view built
   * against a plugin that has none (a test double, or a shell assembling only some tabs) gets its
   * own, so the loop is still whole rather than half-wired. `saveSettings()` rebuilds nothing here:
   * the sync reads settings through a getter, so there is no stale copy to replace.
   */
  private editorSync(): AnnotationEditorSync {
    const provided = this.plugin.annotations;
    if (provided) return provided;
    this.fallbackEditorSync ??= new AnnotationEditorSync(
      { workspace: this.app.workspace, vault: this.app.vault },
      () => this.plugin.settings,
    );
    return this.fallbackEditorSync;
  }

  async onOpen(): Promise<void> {
    // Plugin views offer item cards to the composer; the chat shell keeps them until the next send.
    this.plugin.pluginViews.onAttachToChat = (item) => this.chat.attachToChat(item);
    // An underline clicked in the editor lands here: switch to 批注 and show that card. Registered
    // only while this view is open, so a closed Ark panel cannot swallow the click.
    this.openedEditorSync = this.editorSync();
    this.openedEditorSync.onSelectAnnotation = (annotationId) => {
      void this.revealAnnotation(annotationId);
    };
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
    // Clear only what onOpen installed: a plugin-owned sync keeps its own no-op default, and a
    // closed panel must not swallow a click it can no longer act on.
    if (this.openedEditorSync !== null) {
      this.openedEditorSync.onSelectAnnotation = () => {};
      this.openedEditorSync = null;
    }
    this.disposePluginView?.();
    this.disposePluginView = undefined;
    this.unsubscribePlugins?.();
    this.unsubscribePlugins = undefined;
  }

  /**
   * An underline was clicked: show the `批注` tab and bring that remark's card into view.
   *
   * The tab is switched even when the remark is not in the current list — the panel then simply
   * has no row to highlight, which is the honest outcome for a remark resolved between the click
   * and the load. Nothing here writes.
   */
  private async revealAnnotation(annotationId: string): Promise<void> {
    this.switchTab('annotations');
    await this.annotations.highlight(annotationId);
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

  /**
   * Show a plugin view and position it at something (a notification's location was clicked).
   *
   * The tab is switched first, so the view is mounted before it is asked to reveal: the mount
   * is what starts the view's own data load, and a reveal that ran before it would be lost.
   * A view that declares no `reveal` is still shown - the page's default state is the honest
   * outcome for a view with nothing to position - and an unknown view id (the plugin was
   * disabled since the notice was produced) returns false so the caller can say so.
   */
  revealPluginView(viewId: string, payload: Record<string, string>): boolean {
    const view = this.plugin.pluginViews.views.find(candidate => candidate.id === viewId);
    if (view === undefined) return false;
    this.switchTab(viewId);
    view.reveal?.(payload);
    return true;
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
