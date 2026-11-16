import { ItemView, Modal, Notice, type WorkspaceLeaf } from 'obsidian';
import type { ArkMcpClient, ToolText } from './mcpClient';
import {
  type DowngradeResult,
  type MemoryEntry,
  UNKNOWN_VIA,
  channelOptions,
  downgradeSummary,
  filterByChannel,
  pairReplacements,
  parseMemoryHits,
} from './memoryModel';
import { connectionProblem } from './settings';
import type { ArkSettings } from './settings';

export const MEMORY_VIEW_TYPE = 'ark-memory';

class ConfirmModal extends Modal {
  constructor(
    app: ItemView['app'],
    private readonly message: string,
    private readonly action: string,
    private readonly onConfirm: () => void,
  ) {
    super(app);
  }

  onOpen(): void {
    this.contentEl.createEl('p', { text: this.message });
    const buttons = this.contentEl.createDiv({ cls: 'modal-button-container' });
    buttons.createEl('button', { text: this.action, cls: 'mod-warning' }).onclick = () => {
      this.close();
      this.onConfirm();
    };
    buttons.createEl('button', { text: '取消' }).onclick = () => this.close();
  }
}

class EditModal extends Modal {
  constructor(
    app: ItemView['app'],
    private readonly initial: string,
    private readonly onSave: (text: string) => void,
  ) {
    super(app);
  }

  onOpen(): void {
    const area = this.contentEl.createEl('textarea');
    area.value = this.initial;
    area.rows = 6;
    area.style.width = '100%';
    const buttons = this.contentEl.createDiv({ cls: 'modal-button-container' });
    buttons.createEl('button', { text: '保存', cls: 'mod-cta' }).onclick = () => {
      this.close();
      this.onSave(area.value);
    };
    buttons.createEl('button', { text: '取消' }).onclick = () => this.close();
  }
}

export class MemoryView extends ItemView {
  private entries: MemoryEntry[] = [];
  private keyword = '';
  private channel = '';
  /** '' = every status; the chip row filters without re-fetching. */
  private status = '';
  private problem = '';
  private busy = false;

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
    return MEMORY_VIEW_TYPE;
  }

  getDisplayText(): string {
    return 'Ark memory';
  }

  getIcon(): string {
    return 'brain';
  }

  async onOpen(): Promise<void> {
    await this.refresh();
  }

  async refresh(): Promise<void> {
    this.problem = '';
    try {
      const result = await this.getClient().searchMemory(this.keyword.trim());
      if (result.isError) this.problem = result.text;
      else this.entries = parseMemoryHits(result.text);
    } catch (error) {
      this.problem = connectionProblem(error, this.getSettings());
    }
    // A channel that no longer matches any entry would hide everything.
    if (this.channel && !channelOptions(this.entries).includes(this.channel)) this.channel = '';
    // Same for a status filter: it must never outlive the entries it was filtering.
    if (this.status !== '' && !this.entries.some((entry) => entry.status === this.status)) this.status = '';
    this.render();
  }

  /** Run one write tool, report a failure, and reload the list. */
  private async act(call: () => Promise<ToolText>, done: string): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    try {
      const result = await call();
      new Notice(result.isError ? `Failed: ${result.text}` : done);
    } catch (error) {
      new Notice(connectionProblem(error, this.getSettings()));
    } finally {
      this.busy = false;
    }
    await this.refresh();
  }

  private askForget(entry: MemoryEntry): void {
    new ConfirmModal(
      this.app,
      `Delete this memory? It is no longer used, but copies stay in git history and feedback.jsonl.\n\n${entry.text}`,
      'Delete',
      () => void this.act(() => this.getClient().forget(entry.id), 'Memory deleted.'),
    ).open();
  }

  private askDowngrade(targets: MemoryEntry[]): void {
    const via = this.channel === UNKNOWN_VIA ? 'an unknown channel' : this.channel;
    new ConfirmModal(
      this.app,
      `Downgrade ${targets.length} memor${targets.length === 1 ? 'y' : 'ies'} confirmed via ${via} back to inferred? Each one is its own snapshot and can be undone.`,
      'Downgrade',
      () => void this.downgradeAll(targets),
    ).open();
  }

  private async downgradeAll(targets: MemoryEntry[]): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    const results: DowngradeResult[] = [];
    for (const entry of targets) {
      try {
        const result = await this.getClient().edit({ id: entry.id, status: 'inferred' });
        results.push({ id: entry.id, ok: !result.isError, message: result.text });
      } catch (error) {
        results.push({ id: entry.id, ok: false, message: connectionProblem(error, this.getSettings()) });
      }
    }
    this.busy = false;
    new Notice(downgradeSummary(results), 10000);
    await this.refresh();
  }

  private render(): void {
    const root = this.host ?? this.contentEl;
    root.empty();
    root.addClass('ark-memory');

    const bar = root.createDiv({ cls: 'ark-memory-bar' });
    const search = bar.createEl('input', { type: 'text', placeholder: '搜索记忆' });
    search.value = this.keyword;
    search.onchange = () => {
      this.keyword = search.value;
      void this.refresh();
    };
    bar.createEl('button', { text: '刷新' }).onclick = () => void this.refresh();

    const byChannel = filterByChannel(this.entries, this.channel);
    this.renderFilters(root, byChannel);

    const shown = this.status === '' ? byChannel : byChannel.filter((entry) => entry.status === this.status);

    if (this.problem) {
      root.createEl('p', { text: this.problem, cls: 'mod-warning' });
      return;
    }
    if (shown.length === 0) {
      this.renderEmpty(root, byChannel.length > 0 || this.entries.length > 0);
      return;
    }

    const pairs = pairReplacements(this.entries);
    const list = root.createDiv({ cls: 'ark-memory-list' });
    for (const entry of shown) this.renderCard(list, entry, pairs);
  }

  /**
   * One row of chips instead of two headings ("推断 9", "已确认 3").
   *
   * The headings cut the list into sections that the user had to read past to find the three
   * entries they actually came for; a chip does the same job and stays one line.
   */
  private renderFilters(root: HTMLElement, entries: MemoryEntry[]): void {
    const row = root.createDiv({ cls: 'ark-memory-filters' });
    const count = (status: string): number => entries.filter((entry) => entry.status === status).length;

    const chip = (label: string, value: string): HTMLButtonElement => {
      const button = row.createEl('button', { cls: 'ark-filter-chip', attr: { type: 'button' } });
      button.createSpan({ text: label });
      button.createSpan({ cls: 'ark-filter-count', text: String(value === '' ? entries.length : count(value)) });
      const active = this.status === value;
      button.toggleClass('ark-filter-chip-active', active);
      button.setAttribute('aria-pressed', String(active));
      button.onclick = () => {
        this.status = active ? '' : value;
        this.render();
      };
      return button;
    };

    chip('全部', '');
    chip('推断', 'inferred');
    chip('已确认', 'confirmed');

    // A channel filter only earns its space when the vault has entries from more than one.
    const channels = channelOptions(this.entries);
    if (channels.length > 1) {
      row.createSpan({ cls: 'ark-filter-sep' });
      for (const name of channels) {
        const label = name === UNKNOWN_VIA ? '未知渠道' : name;
        const button = row.createEl('button', { cls: 'ark-filter-chip', attr: { type: 'button' } });
        button.createSpan({ text: label });
        const active = this.channel === name;
        button.toggleClass('ark-filter-chip-active', active);
        button.setAttribute('aria-pressed', String(active));
        button.onclick = () => {
          this.channel = active ? '' : name;
          this.render();
        };
      }
    }

    if (this.channel) {
      row.createSpan({ cls: 'ark-filter-sep' });
      const down = row.createEl('button', { cls: 'ark-filter-chip ark-filter-danger', attr: { type: 'button' } });
      down.createSpan({ text: `降级全部 (${entries.length})` });
      down.disabled = entries.length === 0 || this.busy;
      down.onclick = () => this.askDowngrade(entries);
    }
  }

  /** An empty list without a way out is a dead end, so every empty state offers one action. */
  private renderEmpty(root: HTMLElement, filtered: boolean): void {
    const empty = root.createDiv({ cls: 'ark-empty-state' });
    empty.createDiv({ cls: 'ark-empty-title', text: filtered ? '没有匹配的记忆' : '还没有记忆' });
    empty.createDiv({
      cls: 'ark-empty-hint',
      text: filtered
        ? '换个关键词或筛选看看。'
        : '对话里出现值得记住的偏好或事实时，Ark 会写进这里等你确认。',
    });
    const action = empty.createEl('button', {
      cls: 'ark-empty-action',
      text: filtered ? '清除筛选' : '刷新',
      attr: { type: 'button' },
    });
    action.onclick = () => {
      if (filtered) {
        this.keyword = '';
        this.channel = '';
        this.status = '';
        void this.refresh();
      } else {
        void this.refresh();
      }
    };
  }

  private renderCard(parent: HTMLElement, entry: MemoryEntry, pairs: Map<string, MemoryEntry>): void {
    // The status class drives the accent bar; it was styled but never applied before.
    const card = parent.createDiv({ cls: `ark-memory-row ark-memory-row-${entry.status}` });
    card.setAttribute('data-status', entry.status);

    const chips = card.createDiv({ cls: 'ark-memory-chips' });
    if (entry.kind !== '') chips.createSpan({ cls: 'ark-memory-chip', text: entry.kind });
    const statusChip = chips.createSpan({
      cls: `ark-memory-chip ark-memory-chip-status ark-memory-chip-${entry.status}`,
      text: statusLabel(entry.status),
    });
    // The id is what `ark trace` and the tools take, so keep it on hover rather than in the text.
    statusChip.title = entry.id;
    if (entry.status === 'confirmed') {
      chips.createSpan({ cls: 'ark-memory-chip', text: entry.confirmedVia ?? UNKNOWN_VIA });
    }

    card.createDiv({ cls: 'ark-memory-text', text: entry.text });
    if (entry.quote) card.createDiv({ cls: 'ark-memory-meta', text: `引用：${entry.quote}` });
    card.createDiv({ cls: 'ark-memory-meta', text: `来源：${entry.source || '无'}` });

    if (entry.supersedes) {
      const old = pairs.get(entry.id);
      const note = card.createDiv({ cls: 'ark-memory-replaces' });
      note.createEl('div', { text: `替换 ${entry.supersedes}；确认后将删除旧条目。` });
      if (old) note.createEl('blockquote', { text: old.text });
      else note.createEl('div', { text: '（旧条目不在此列表中）' });
    }

    const buttons = card.createDiv({ cls: 'ark-memory-buttons' });
    if (entry.status === 'inferred') {
      buttons.createEl('button', { text: '确认', cls: 'mod-cta' }).onclick = () =>
        void this.act(() => this.getClient().confirm(entry.id), '记忆已确认。');
    }
    buttons.createEl('button', { text: '编辑' }).onclick = () =>
      new EditModal(this.app, entry.text, (text) => {
        if (text.trim() === entry.text) return;
        void this.act(() => this.getClient().edit({ id: entry.id, text }), '记忆已编辑。');
      }).open();
    buttons.createEl('button', { text: '删除', cls: 'mod-warning' }).onclick = () => this.askForget(entry);
  }
}

function statusLabel(status: string): string {
  switch (status) {
    case 'confirmed':
      return '已确认';
    case 'rejected':
      return '已驳回';
    case 'forgotten':
      return '已删除';
    default:
      return '推断';
  }
}
