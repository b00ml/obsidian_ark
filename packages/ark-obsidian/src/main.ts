import { Notice, Plugin, editorInfoField } from 'obsidian';
import { ArkMcpClient } from './mcpClient';
import { type ArkSettings, mergeSettings } from './settings';
import { generatePrompt } from './currentNoteCommands';
import { AnnotationEditorSync } from './annotationEditorHost';
import { annotationUnderlineExtension } from './annotationEditor';
import { ARK_MAIN_VIEW_TYPE, ArkMainView } from './mainView';
import { PluginViews } from './pluginViews';
import { notificationElement } from './notifications';

export default class ArkPlugin extends Plugin {
  declare settings: ArkSettings;
  private client: ArkMcpClient | null = null;
  declare pluginViews: PluginViews;
  private editorSync: AnnotationEditorSync | null = null;

  private readonly openNote = (path: string): void => {
    void this.app.workspace.openLinkText(path, '', false);
  };

  /**
   * The editor side of the annotation feature: which note is open and its remarks, plus the one
   * CM6 extension that paints them.
   *
   * Built on first use rather than in `onload`, for the same reason `mcp()` is: the panel and the
   * editor are both optional, and a session that never opens a note should not pay for either.
   * One instance per plugin, so the extension and the 批注 tab read the same store.
   */
  get annotations(): AnnotationEditorSync {
    this.editorSync ??= new AnnotationEditorSync(
      { workspace: this.app.workspace, vault: this.app.vault },
      () => this.settings,
    );
    return this.editorSync;
  }

  async onload(): Promise<void> {
    this.settings = mergeSettings(await this.loadData());
    this.pluginViews = new PluginViews(() => this.settings, this.openNote);
    // task reminders arrive through the plugin notification channel; each pending one is
    // shown as an Obsidian notice whose location opens the note
    this.pluginViews.onNotification = record => {
      const fragment = document.createDocumentFragment();
      fragment.append(notificationElement(record, this.openNote));
      new Notice(fragment);
    };
    this.registerInterval(window.setInterval(() => { void this.pluginViews.refresh(); }, 15000));
    void this.pluginViews.refresh();
    this.registerView(ARK_MAIN_VIEW_TYPE, (leaf) => new ArkMainView(leaf, this));
    this.addRibbonIcon('sparkles', 'Open Ark', () => void this.openMainView());
    this.addCommand({ id: 'open-ark', name: 'Open Ark', callback: () => void this.openMainView() });
    this.addCommand({ id: 'summarize-current-note', name: 'Summarize this note', callback: () => void this.summarizeCurrentNote() });
    this.addCommand({ id: 'organize-current-note', name: 'Organize this note', callback: () => void this.organizeCurrentNote() });
    this.addCommand({ id: 'ask-about-current-note', name: 'Ask about this note', callback: () => void this.askAboutCurrentNote() });
    this.attachAnnotationUnderlines();
  }

  /**
   * Register the one editor extension and start following the active note.
   *
   * `registerEditorExtension` is Obsidian's own lifecycle: it applies to every markdown editor,
   * including ones opened later, and unregisters on unload. The shared object behind it owns the
   * listening, so a second call (a plugin reload) cannot double it.
   */
  private attachAnnotationUnderlines(): void {
    const sync = this.annotations;
    this.registerEditorExtension(
      annotationUnderlineExtension({
        store: sync.store,
        // Obsidian's own editor→note field: the one way to know which note an editor shows.
        noteField: editorInfoField,
        onSelect: (annotationId) => sync.select(annotationId),
      }),
    );
    this.register(() => sync.stop());
    sync.start();
  }

  async onunload(): Promise<void> {
    this.pluginViews.dispose();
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
    this.pluginViews.dispose();
    void this.pluginViews.refresh();
  }

  /** Point the drawer at the conversation the user was last in. Saving per session, not per token. */
  rememberSession(sessionId: string): void {
    if (!sessionId || this.settings.lastSessionId === sessionId) return;
    this.settings.lastSessionId = sessionId;
    // Not saveSettings(): that also drops the MCP client, which mid-conversation would be rude.
    void this.saveData(this.settings);
  }

  /** Re-apply the theme to every open Ark view (the settings changed). */
  applyThemeToMainViews(): void {
    for (const leaf of this.app.workspace.getLeavesOfType(ARK_MAIN_VIEW_TYPE)) {
      if (leaf.view instanceof ArkMainView) leaf.view.applyTheme();
    }
  }

  private async openMainView(): Promise<void> {
    const existing = this.app.workspace.getLeavesOfType(ARK_MAIN_VIEW_TYPE)[0];
    const leaf = existing ?? this.app.workspace.getRightLeaf(false);
    if (!leaf) return;
    await leaf.setViewState({ type: ARK_MAIN_VIEW_TYPE, active: true });
    await this.app.workspace.revealLeaf(leaf);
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
      new Notice('没有活动笔记');
      return;
    }

    const mainView = await this.getMainView();
    if (mainView) {
      mainView.switchTab('chat');
      mainView.chatView.prefillAskPrompt(file.path);
    }
  }

  private async executeCurrentNoteCommand(command: 'summarize' | 'organize'): Promise<void> {
    const file = this.app.workspace.getActiveFile();
    if (!file) {
      new Notice('没有活动笔记');
      return;
    }

    const prompt = generatePrompt(command, file.path);
    if (!prompt) {
      return;
    }

    const mainView = await this.getMainView();
    if (mainView) {
      mainView.switchTab('chat');
      mainView.chatView.sendUserMessage(prompt);
    }
  }

  private async getMainView(): Promise<ArkMainView | null> {
    await this.openMainView();
    const leaf = this.app.workspace.getLeavesOfType(ARK_MAIN_VIEW_TYPE)[0];
    return leaf?.view instanceof ArkMainView ? leaf.view : null;
  }
}
