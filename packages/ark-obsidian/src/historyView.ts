import { createGenerationGuard, mountSplitDiffView } from '../../ark-ui/src/index';
import { ItemView, Modal, Notice, type WorkspaceLeaf } from 'obsidian';
import { type HistoryFilter, emptyFilter, historyArgs, sourceOptions, undoArgs } from './historyFilter';
import { type HistoryEntry, parseHistory } from './historyLineParser';
import { type ArkMcpClient, type ToolText } from './mcpClient';
import { connectionProblem } from './settings';
import type { ArkSettings } from './settings';
import { parseUndoResult } from './undoResultParser';

export const HISTORY_VIEW_TYPE = 'ark-history';

class ConfirmModal extends Modal {
  constructor(
    app: ItemView['app'],
    private readonly message: string,
    private readonly onConfirm: () => void,
  ) {
    super(app);
  }

  onOpen(): void {
    this.contentEl.createEl('p', { text: this.message });
    const buttons = this.contentEl.createDiv({ cls: 'modal-button-container' });
    buttons.createEl('button', { text: '撤销', cls: 'mod-warning' }).onclick = () => {
      this.close();
      this.onConfirm();
    };
    buttons.createEl('button', { text: '取消' }).onclick = () => this.close();
  }
}

export class HistoryView extends ItemView {
  private filter: HistoryFilter = emptyFilter();
  private entries: HistoryEntry[] = [];
  private knownSources: string[] = [];
  private selected = new Set<string>();
  private expanded = new Set<string>();
  private diffs = new Map<string, string>();
  /** Shas whose stored text is a connection problem, not a diff (rendered as an error state). */
  private diffProblems = new Set<string>();
  private problem = '';
  private conflicts: string[] = [];
  /**
   * One monotonic generation token covering BOTH the list refresh and the diff fetch: when the
   * user changes a filter, refreshes, or expands another snapshot, every in-flight older request
   * resolves to `null` and is silently dropped instead of overwriting newer view state.
   */
  private requests = createGenerationGuard();
  /** Unmount callbacks for the mounted SplitDiffViews of the current render pass. */
  private diffMounts: Array<() => void> = [];

  constructor(
    leaf: WorkspaceLeaf,
    private readonly getClient: () => ArkMcpClient,
    private readonly getSettings: () => ArkSettings,
  ) {
    super(leaf);
  }

  /** Element to render into when embedded in the main view; null when used as a standalone view. */
  host: HTMLElement | null = null;

  getViewType(): string {
    return HISTORY_VIEW_TYPE;
  }

  getDisplayText(): string {
    return 'Ark history';
  }

  getIcon(): string {
    return 'history';
  }

  async onOpen(): Promise<void> {
    await this.refresh();
  }

  /** Fill the path filter with the note that is open, then reload. */
  async filterByActiveNote(): Promise<void> {
    this.filter.path = this.app.workspace.getActiveFile()?.path ?? '';
    await this.refresh();
  }

  async refresh(): Promise<void> {
    let outcome: ToolText | null = null;
    try {
      outcome = await this.requests.run(() => this.getClient().history({ ...historyArgs(this.filter) }));
    } catch (error) {
      // `run` only rethrows when this request is still the newest generation.
      outcome = { isError: true, text: connectionProblem(error, this.getSettings()) };
    }
    if (outcome === null) return; // a newer refresh/expand superseded this one — stay silent
    this.problem = '';
    if (outcome.isError) {
      this.problem = outcome.text;
    } else {
      this.applyList(parseHistory(outcome.text));
    }
    this.render();
  }

  /** Accept a freshly fetched (already filtered) row list and re-derive the view state from it. */
  private applyList(entries: HistoryEntry[]): void {
    this.entries = entries;
    this.knownSources = sourceOptions([...entries, ...this.knownSources.map(sourceStub)], this.filter.source);
    const present = new Set(entries.map((e) => e.sha));
    this.selected = new Set([...this.selected].filter((sha) => present.has(sha)));
  }

  private async expand(entry: HistoryEntry): Promise<void> {
    const collapsing = this.expanded.has(entry.sha);
    if (collapsing) this.expanded.delete(entry.sha);
    else this.expanded.add(entry.sha);
    // Paint the toggle immediately so an expansion shows its pending state without waiting.
    this.render();
    if (collapsing) return;
    if (this.diffs.has(entry.sha) || this.diffProblems.has(entry.sha)) return; // already cached
    try {
      // `history` has no per-commit lookup, so ask for the diff of rows at this path/source.
      const rows = await this.requests.run(async () => {
        const result = await this.getClient().history({ ...historyArgs(this.filter, { diff: true }), limit: 200 });
        return parseHistory(result.text);
      });
      if (rows === null) return; // a newer refresh/expand superseded this fetch — stay silent
      for (const row of rows) this.diffs.set(row.sha, row.diff ?? '');
      // This fetch carried the same filtered list as a refresh would; adopting it keeps the view
      // on the newest generation even when it superseded a slower in-flight refresh.
      this.applyList(rows);
    } catch (error) {
      // `run` rethrows only when this fetch is still the newest generation; superseded
      // failures already resolved to null and never reach this catch.
      this.diffProblems.add(entry.sha);
      this.diffs.set(entry.sha, connectionProblem(error, this.getSettings()));
    }
    this.render();
  }

  private askUndo(): void {
    const args = undoArgs(this.entries, [...this.selected], this.filter);
    if (!args) {
      new Notice('选一个快照，或在不设筛选时选一段连续的快照。');
      return;
    }
    const count = 'commit' in args ? 1 : this.selected.size;
    new ConfirmModal(this.app, `撤销这 ${count} 个快照？撤销本身也是一次快照，可以再撤销。`, () =>
      void this.runUndo(args),
    ).open();
  }

  private async runUndo(args: Record<string, unknown>): Promise<void> {
    this.conflicts = [];
    try {
      const outcome = parseUndoResult(await this.getClient().undo(args));
      if (outcome.kind === 'ok') {
        new Notice(`已撤销 ${outcome.undone.length} 个快照。`);
        this.selected.clear();
        this.diffs.clear();
        this.diffProblems.clear();
      } else if (outcome.kind === 'conflict') {
        this.conflicts = outcome.files;
        new Notice('撤销与后续改动冲突，详见面板里的文件列表。');
      } else {
        new Notice(`撤销失败：${outcome.message}`);
      }
    } catch (error) {
      new Notice(connectionProblem(error, this.getSettings()));
    }
    await this.refresh();
  }

  private render(): void {
    // Drop the previous render's SplitDiffView mounts before rebuilding the DOM.
    for (const unmount of this.diffMounts) unmount();
    this.diffMounts = [];
    const root = this.host ?? this.contentEl;
    root.empty();
    root.addClass('ark-history');

    const bar = root.createDiv({ cls: 'ark-history-bar' });
    const source = bar.createEl('select');
    source.createEl('option', { text: '所有来源', value: '' });
    for (const name of this.knownSources) source.createEl('option', { text: name, value: name });
    source.value = this.filter.source;
    source.onchange = () => {
      this.filter.source = source.value;
      void this.refresh();
    };

    const path = bar.createEl('input', { type: 'text', placeholder: '笔记路径' });
    path.value = this.filter.path;
    path.onchange = () => {
      this.filter.path = path.value;
      void this.refresh();
    };
    bar.createEl('button', { text: '当前笔记' }).onclick = () => void this.filterByActiveNote();
    bar.createEl('button', { text: '刷新' }).onclick = () => void this.refresh();
    const undo = bar.createEl('button', { text: `撤销已选 (${this.selected.size})`, cls: 'mod-warning' });
    undo.disabled = this.selected.size === 0;
    undo.onclick = () => this.askUndo();

    if (this.problem) root.createEl('p', { text: this.problem, cls: 'mod-warning' });
    if (this.conflicts.length > 0) {
      const box = root.createDiv({ cls: 'ark-conflicts' });
      box.createEl('strong', { text: '撤销时在这些文件中遇到冲突：' });
      const list = box.createEl('ul');
      for (const file of this.conflicts) list.createEl('li', { text: file });
    }
    if (!this.problem && this.entries.length === 0) {
      const empty = root.createDiv({ cls: 'ark-empty-state' });
      const filtered = this.filter.source !== '' || this.filter.path.trim() !== '';
      empty.createDiv({ cls: 'ark-empty-title', text: filtered ? '没有匹配的 Ark 快照' : '还没有快照' });
      empty.createDiv({
        cls: 'ark-empty-hint',
        text: filtered
          ? '每轮写入都会留一个快照。换个筛选条件，或先在对话里让 Ark 改一篇笔记。'
          : '先在对话里让 Ark 改一篇笔记，那一轮会自动留下一个可以撤销的快照。',
      });
      // An empty list with no way out is a dead end; the way out depends on why it is empty.
      const action = empty.createEl('button', {
        cls: 'ark-empty-action',
        text: filtered ? '清除筛选' : '刷新',
        attr: { type: 'button' },
      });
      action.onclick = () => {
        if (filtered) {
          this.filter.source = '';
          this.filter.path = '';
        }
        void this.refresh();
      };
      return;
    }

    // One timeline, newest first: the date is the rail's tick, the badge says who wrote it.
    const list = root.createDiv({ cls: 'ark-history-list' });
    for (const entry of this.entries) {
      const row = list.createDiv({ cls: 'ark-history-entry' });
      const box = row.createEl('input', { type: 'checkbox', cls: 'ark-history-check' });
      box.checked = this.selected.has(entry.sha);
      box.setAttribute('aria-label', `选择 ${entry.date} 的快照`);
      box.onchange = () => {
        if (box.checked) this.selected.add(entry.sha);
        else this.selected.delete(entry.sha);
        this.render();
      };

      const body = row.createDiv({ cls: 'ark-history-body' });
      const head = body.createDiv({ cls: 'ark-history-head' });
      head.onclick = () => void this.expand(entry);
      head.createSpan({ cls: 'ark-history-when', text: entry.date });
      if (entry.source !== '') {
        const badge = head.createSpan({ cls: 'ark-history-badge', text: entry.source });
        badge.dataset.source = entry.source;
      }
      head.createSpan({ cls: 'ark-history-summary', text: entry.summary });

      if (!this.expanded.has(entry.sha)) continue;
      const text = this.diffs.get(entry.sha);
      const mount = body.createDiv({ cls: 'ark-history-diff ark-history-diff-mount' });
      if (text === undefined) {
        this.diffMounts.push(mountSplitDiffView(mount, { loading: true }));
      } else if (this.diffProblems.has(entry.sha)) {
        this.diffMounts.push(mountSplitDiffView(mount, { error: text }));
      } else {
        this.diffMounts.push(mountSplitDiffView(mount, { diff: text }));
      }
    }
  }
}

// Sources seen earlier stay in the dropdown after a filter narrows the list.
function sourceStub(source: string): HistoryEntry {
  return { sha: '', date: '', subject: '', source, summary: '' };
}
