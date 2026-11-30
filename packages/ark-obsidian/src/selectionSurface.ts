/**
 * 划词浮条的宿主接线: turn Obsidian's editor events into the selection bar, and the right-click
 * menu / `Mod+Shift+M` into the same surface.
 *
 * Three entry points, one bar:
 *
 *  - **selecting text** in Live Preview shows the bar next to it, unless the writer turned
 *    「划词自动显示快捷浮条」 off;
 *  - **the editor's right-click menu** carries the four actions as a submenu, in both Live
 *    Preview and Reading View — that is what keeps the surface reachable with the bar off;
 *  - **`Mod+Shift+M`** opens the tag picker for the current selection, in both modes.
 *
 * Reading View has no editor, so the passage comes from the DOM's own selection and the note
 * text from the vault. A rendered selection may not appear verbatim in the source (emphasis,
 * links), in which case the capture refuses rather than storing an anchor nothing can relocate.
 *
 * Everything stateful lives in the bar (`selectionBar.ts`); this class owns only the listeners
 * and the "should the bar appear at all" rules, which is what the settings toggle changes.
 */

import {
  MarkdownView,
  Menu,
  Notice,
  type Editor,
  type MenuItem,
  type TFile,
} from 'obsidian';
import type { ChatAttachment } from './chatClient';
import type { ArkSettings } from './settings';
import { selectionContextAt, captureSelection, type SelectionContext } from './selection';
import {
  SELECTION_ACTION_LABELS,
  SelectionBar,
  type ResolvedSelection,
  type SelectionAction,
  type SelectionRect,
} from './selectionBar';

/** How much of a selection identifies it, so a drag does not rebuild the bar on every step. */
const SELECTION_KEY_CHARS = 48;
/** Where the bar goes when the host cannot report a rectangle (jsdom, a hidden leaf). */
const FALLBACK_RECT: SelectionRect = { left: 32, top: 64, bottom: 96, width: 0 };

/** What the plugin provides: the app, the settings, and the chat + tally sinks. */
export interface SelectionHostDeps {
  app: {
    workspace: {
      getActiveViewOfType<T>(type: new (...args: never[]) => T): T | null;
      getActiveFile(): TFile | null;
      on(name: string, callback: (...args: never[]) => unknown): unknown;
      offref(ref: unknown): void;
    };
    vault: {
      read(file: TFile): Promise<string>;
      getAbstractFileByPath(path: string): unknown;
    };
  };
  settings(): ArkSettings;
  /** Hand a captured passage to the chat composer as a removable chip. */
  attach(item: ChatAttachment): void;
  /** A remark was stored (bump the tally the tab badge and the next request share, reload). */
  stored(path: string): void;
}

/** The view's container element, when the host view has one. */
function containerOf(view: unknown): HTMLElement | null {
  const el = (view as { containerEl?: unknown } | null)?.containerEl;
  // Structural check: `instanceof HTMLElement` would need the global, and a test environment
  // without it would fail here instead of testing the rule. A container is anything with
  // `ownerDocument` and `contains`.
  if (el === null || typeof el !== 'object') return null;
  const candidate = el as Partial<HTMLElement>;
  return typeof candidate.contains === 'function' && candidate.ownerDocument !== undefined
    ? (candidate as HTMLElement)
    : null;
}

/** The viewport rectangle of the DOM selection inside `container`, or null. */
function domSelectionRect(container: HTMLElement): SelectionRect | null {
  const selection = container.ownerDocument.getSelection();
  if (selection === null || selection.rangeCount === 0 || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  if (!container.contains(range.commonAncestorContainer)) return null;
  const rect = range.getBoundingClientRect();
  // Nothing measurable (jsdom, or a selection in a hidden leaf): the caller falls back, because
  // a bar at (0, 0) is indistinguishable from one stuck in the corner of the window.
  if (rect.left === 0 && rect.top === 0 && rect.width === 0 && rect.height === 0) return null;
  return { left: rect.left, top: rect.top, bottom: rect.bottom, width: rect.width };
}

/** The selection key the automatic bar dedupes on: the note plus the start of the passage. */
function selectionKey(path: string, context: SelectionContext): string {
  return `${path}\u0000${context.text.slice(0, SELECTION_KEY_CHARS)}`;
}

export class SelectionSurface {
  readonly bar: SelectionBar;
  private refs: unknown[] = [];
  private disposers: Array<() => void> = [];
  /** The selection the open bar belongs to, so one drag does not rebuild it per step. */
  private shownKey: string | null = null;
  private disposed = false;

  constructor(private readonly deps: SelectionHostDeps) {
    this.bar = new SelectionBar({
      resolve: () => this.resolve(),
      attach: (item) => this.deps.attach(item),
      stored: (path) => this.deps.stored(path),
      activePath: () => this.activePath(),
      settings: () => this.deps.settings(),
    });
  }

  /** Register every listener; called once from `ArkPlugin.onload`. */
  install(): void {
    const workspace = this.deps.app.workspace;
    const listen = (name: string, callback: (...args: never[]) => void): void => {
      this.refs.push(workspace.on(name, callback as (...args: never[]) => unknown));
    };

    // `editor-change` fires for a selection change too, and is the only event that does in
    // Live Preview. It is read-only here: the editor's focus and selection are never touched.
    listen('editor-change', (editor: Editor, info: { file?: TFile | null }) => {
      const path = info?.file?.path ?? this.activePath();
      if (path === null) return;
      this.onEditorSelection(editor, path);
    });
    // The editor's own menu covers both Live Preview and Reading View in one registration.
    listen('editor-menu', (menu: Menu, editor: Editor, info: { file?: TFile | null }) => {
      const path = info?.file?.path ?? this.activePath();
      if (path === null) return;
      this.fillMenu(menu, path, editor);
    });
    // A note switch (or a closed leaf) invalidates the bar: it acts on the note it was drawn for.
    listen('file-open', () => this.onNoteChanged());
    listen('active-leaf-change', () => this.onNoteChanged());

    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') this.hide();
    };
    // Capture phase: the bar must go whether or not the editor handles the key first. Only
    // `Esc` lives here — `Mod+Shift+M` is a real command on the plugin, so the user can remap
    // it and it shows up in Obsidian's own hotkey list.
    document.addEventListener('keydown', onKeyDown, true);
    this.disposers.push(() => document.removeEventListener('keydown', onKeyDown, true));

    const onPointerDown = (event: MouseEvent): void => {
      const bar = document.querySelector('.ark-selection-bar');
      if (bar === null) return;
      // Structural, not `instanceof Node`: the global is absent in some hosts, and a click on
      // the bar's own controls must not be mistaken for an outside click.
      const target = event.target as { nodeType?: unknown } | null;
      if (target !== null && typeof target.nodeType === 'number' && bar.contains(target as unknown as Node)) return;
      // An outside click dismisses the bar and creates nothing.
      this.hide();
    };
    document.addEventListener('mousedown', onPointerDown, true);
    this.disposers.push(() => document.removeEventListener('mousedown', onPointerDown, true));
  }

  /** Stop every listener and drop the bar (plugin unload). */
  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    for (const ref of this.refs) {
      try {
        this.deps.app.workspace.offref(ref);
      } catch {
        // A stale reference is already gone; that is the desired state anyway.
      }
    }
    this.refs = [];
    for (const dispose of this.disposers) dispose();
    this.disposers = [];
    this.bar.dispose();
    this.shownKey = null;
  }

  /** Drop what is showing now (the automatic bar was switched off, or a note changed). */
  hide(): void {
    this.bar.hide();
    this.shownKey = null;
  }

  /**
   * `Mod+Shift+M` and the `为划选文字加批注` command: open the tag picker for the current
   * selection, in Live Preview or Reading View.
   *
   * It goes straight to the picker rather than opening the four-action row: the shortcut exists
   * to record a remark without reaching for the mouse, and the bar's own row is one click away
   * whenever that is what the writer wanted.
   */
  annotateSelection(): void {
    void this.withSelection((selection) => {
      this.bar.beginAt(this.selectionRect(), selection.path, 'annotate');
    });
  }

  /** Resolve the selection, then hand it to `use`; says why when there is nothing to act on. */
  private async withSelection(use: (selection: ResolvedSelection) => void): Promise<void> {
    const selection = await this.resolve();
    if (selection === null) {
      new Notice('没有可用的选区：先划选一段文字。');
      return;
    }
    use(selection);
  }

  // ------------------------------------------------------------------ rules

  /** The automatic bar: Live Preview only, and only while the setting is on. */
  private onEditorSelection(editor: Editor, path: string): void {
    const context = this.deps.settings().selectionBar ? captureSelection(editor, path) : null;
    if (context === null) {
      // Nothing selected any more (a collapsed caret, a deleted range), or the feature is off.
      if (this.bar.isOpenFor(path)) this.hide();
      else this.shownKey = null;
      return;
    }
    const view = this.deps.app.workspace.getActiveViewOfType(MarkdownView);
    // Reading View has no editor, so `editor-change` cannot come from it; a legacy (source)
    // mode still does, and the bar is wanted there too.
    if (view === null) return;
    const key = selectionKey(path, context);
    if (this.bar.isOpenFor(path) && this.shownKey === key) return;
    this.shownKey = key;
    this.bar.show(this.selectionRect(), path);
  }

  private onNoteChanged(): void {
    this.hide();
  }

  /**
   * The four actions as one editor-menu submenu.
   *
   * A submenu rather than four top-level items: the menu is shared with every other plugin and
   * the note's own commands, and an annotation surface is a group, not four unrelated verbs.
   * `attach` and `rewrite` need an editor position, so in Reading View they are left out rather
   * than offered and refused.
   */
  private fillMenu(menu: Menu, path: string, editor: Editor): void {
    const context = captureSelection(editor, path);
    menu.addItem((entry) => {
      entry.setTitle('Ark 批注');
      const sub = submenuOf(entry);
      if (sub === null) {
        // A host without submenus still gets the one action a right-click usually means.
        entry.onClick(() => this.bar.beginAt(this.selectionRect(), path, 'annotate'));
        return;
      }
      const add = (action: SelectionAction, enabled: boolean): void => {
        sub.addItem((item) =>
          item
            .setTitle(SELECTION_ACTION_LABELS[action])
            .setDisabled(!enabled)
            .onClick(() => this.bar.beginAt(this.selectionRect(), path, action)),
        );
      };
      add('attach', context !== null);
      add('rewrite', context !== null);
      add('annotate', true);
      add('delete', context !== null);
    });
  }

  // ------------------------------------------------------------------ reading the host

  /** The markdown view in front with its note path, when it has an editor. */
  private activeEditor(): { editor: Editor; path: string } | null {
    const view = this.deps.app.workspace.getActiveViewOfType(MarkdownView);
    if (view === null) return null;
    const path = view.file?.path ?? this.activePath();
    if (path === null) return null;
    return { editor: view.editor, path };
  }

  private activePath(): string | null {
    return this.deps.app.workspace.getActiveFile()?.path ?? null;
  }

  /** The rectangle the bar is placed against: the DOM selection when it measures, else a default. */
  private selectionRect(): SelectionRect {
    const view = this.deps.app.workspace.getActiveViewOfType(MarkdownView);
    const container = containerOf(view);
    if (container !== null) {
      const rect = domSelectionRect(container);
      if (rect !== null) return rect;
    }
    return FALLBACK_RECT;
  }

  /**
   * Capture the passage as it is now, in either mode.
   *
   * Live Preview answers from the editor's own positions (exact, even for a passage full of
   * Markdown). Reading View has no positions, so it locates the rendered selection in the
   * note's text; when that fails the selection is reported as unusable rather than stored as an
   * anchor nothing could relocate.
   */
  private async resolve(): Promise<ResolvedSelection | null> {
    const editor = this.activeEditor();
    if (editor !== null) {
      const context = captureSelection(editor.editor, editor.path);
      return context === null ? null : { path: editor.path, context, editor: editor.editor };
    }
    const view = this.deps.app.workspace.getActiveViewOfType(MarkdownView);
    const path = view?.file?.path ?? this.activePath();
    if (path === null) return null;
    const container = containerOf(view);
    const selected = container?.ownerDocument.getSelection()?.toString() ?? '';
    if (selected.trim() === '') return null;
    const file = this.deps.app.vault.getAbstractFileByPath(path) as TFile | null;
    if (file === null || typeof (file as { path?: unknown }).path !== 'string') return null;
    const text = await this.deps.app.vault.read(file);
    const context = selectionContextAt(text, selected, path);
    if (context === null) {
      new Notice('这段选区在原文里定位不到（可能含格式），请改用编辑区里划选。');
      return null;
    }
    return { path, context, editor: null };
  }
}

/**
 * The submenu factory on a `MenuItem`, when the host has one.
 *
 * `setSubmenu` ships in Obsidian's runtime but is absent from the published typings, so it is
 * read structurally: the item is usable with or without it.
 */
function submenuOf(item: MenuItem): Menu | null {
  const candidate = item as MenuItem & { setSubmenu?: () => Menu };
  return typeof candidate.setSubmenu === 'function' ? candidate.setSubmenu() : null;
}
