/** Service-declared trusted frontend modules; the shell owns their view lifecycle. */
import type { ChatAttachment } from './chatClient';
import { ReminderNotification } from './notifications';

export interface PluginView {
  id: string;
  label: string;
  icon: string;
  mount(container: HTMLElement): void | (() => void);
  /**
   * Position this view at something the shell was sent to (`{job: '<id>'}`), called after the
   * tab is switched to it. Optional: a view that has nothing to position simply ignores it,
   * and a routed notice then lands on the page's default state.
   */
  reveal?(target: Record<string, string>): void;
}

export interface PluginStatus {
  name: string;
  version: string;
  state: string;
  error: string | null;
  view: string | null;
  /** The plugin declared settings, so `/v1/plugins/<name>/settings` exists. */
  settings: boolean;
  /** The plugin declared the notification channel, so `/v1/plugins/<name>/notifications` exists. */
  notifications: boolean;
}

interface ViewContext {
  registerView(view: PluginView): () => void;
  request(path: string, init?: RequestInit): Promise<unknown>;
  openNote(path: string): void;
  /** Offer an item card to the chat composer; the chat shell owns the pending list. */
  attachToChat(item: ChatAttachment): void;
}


/**
 * The attachment a plugin may offer, as plain text fields: `kind` names it, the rest is
 * optional. Anything malformed is dropped rather than thrown - a plugin with a broken card
 * must not break its whole view.
 */
function attachmentOf(item: unknown): ChatAttachment | null {
  if (typeof item !== 'object' || item === null) return null;
  const raw = item as Record<string, unknown>;
  const kind = typeof raw.kind === 'string' ? raw.kind.trim() : '';
  if (kind === '') return null;
  const clean: ChatAttachment = { kind };
  for (const key of ['id', 'path', 'title', 'snippet'] as const) {
    const value = raw[key];
    if (typeof value === 'string' && value.trim() !== '') clean[key] = value.trim();
  }
  return clean;
}

interface FrontendModule {
  setup(ctx: ViewContext): void | (() => void) | Promise<void | (() => void)>;
}

async function browserModule(source: string): Promise<FrontendModule> {
  const url = URL.createObjectURL(new Blob([source], { type: 'text/javascript' }));
  try { return await import(/* @vite-ignore */ url) as FrontendModule; }
  finally { URL.revokeObjectURL(url); }
}

export class PluginViews {
  readonly views: PluginView[] = [];
  statuses: PluginStatus[] = [];
  error = '';
  private signature = '';
  private generation = 0;
  private refreshing = false;
  private readonly disposers: Array<() => void> = [];
  private readonly listeners = new Set<() => void>();
  private readonly delivered = new Set<string>();
  /** Called once per newly seen notification; the shell turns it into an Obsidian Notice. */
  onNotification: (notification: ReminderNotification) => void = () => {};
  /** Called when a plugin view offers an item card; the chat shell mounts it as a chip. */
  onAttachToChat: (item: ChatAttachment) => void = () => {};

  constructor(
    private readonly settings: () => { serverUrl: string; token: string },
    private readonly openNote: (path: string) => void,
    private readonly fetcher: (url: string, options?: RequestInit) => Promise<Response> = fetch.bind(globalThis),
    private readonly loadModule = browserModule,
  ) {}

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  private changed(): void { this.listeners.forEach(listener => listener()); }

  private async request(path: string, init?: RequestInit): Promise<Response> {
    const settings = this.settings();
    const result = await this.fetcher(settings.serverUrl.replace(/\/+$/, '') + path,
      { ...init, headers: { Authorization: `Bearer ${settings.token}`, ...init?.headers } });
    if (!result.ok) {
      const detail = await result.json().then(body => (body as { error?: string })?.error).catch(() => null);
      throw Error(detail ? `${detail} (HTTP ${result.status})` : `Ark plugins: HTTP ${result.status}`);
    }
    return result;
  }

  /** Authenticated plugin JSON request for the base panels; rejects with the server's error detail. */
  async fetchJson(path: string, init?: RequestInit): Promise<unknown> {
    return (await this.request(path, init)).json();
  }

  private clear(): void {
    this.release(this.disposers);
    this.views.splice(0);
  }

  private release(disposers: Array<() => void>, plugin?: PluginStatus): void {
    while (disposers.length) {
      try { disposers.pop()!(); }
      catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        if (plugin) plugin.error = message;
        else this.error = message;
      }
    }
  }

  /** Poll the plugins the catalog flags as a notification channel, show each pending
   * notification once per identity and keep confirming its receipt while the server still
   * lists it: a receipt lost to a restart or a failed request converges on a later cycle
   * without a second display, and nothing is recorded as delivered without its
   * confirmation. A failed poll retries next cycle. */
  private async deliver(plugins: PluginStatus[]): Promise<void> {
    for (const plugin of plugins) {
      if (plugin.state !== 'enabled' || !plugin.notifications) continue;
      try {
        const result = await this.fetchJson(`/v1/plugins/${plugin.name}/notifications`) as
          { notifications?: ReminderNotification[] };
        for (const record of result.notifications ?? []) {
          const key = `${plugin.name}:${record.id}`;
          if (!this.delivered.has(key)) {
            this.delivered.add(key);
            this.onNotification(record);
          }
          await this.request(`/v1/plugins/${plugin.name}/notifications`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id: record.id }),
          }).catch(() => undefined);
        }
      } catch { /* this plugin's poll failed; the next cycle tries again */ }
    }
  }

  async refresh(): Promise<void> {
    if (this.refreshing) return;
    this.refreshing = true;
    const generation = this.generation;
    try {
      const catalog = await (await this.request('/v1/plugins')).json() as { plugins: PluginStatus[] };
      if (generation !== this.generation) return;
      await this.deliver(catalog.plugins);
      const signature = JSON.stringify([this.settings(), catalog.plugins]);
      if (signature === this.signature) return;
      this.clear();
      this.signature = '';
      this.statuses = catalog.plugins;
      this.error = '';
      let loaded = true;
      for (const plugin of this.statuses) {
        if (plugin.state !== 'enabled' || !plugin.view) continue;
        const retained: Array<() => void> = [];
        try {
          const module = await this.loadModule(await (await this.request(plugin.view, { cache: 'no-store' })).text());
          if (generation !== this.generation) return;
          const dispose = await module.setup({
            registerView: view => {
              if (!view.id || typeof view.mount !== 'function') throw Error('Invalid plugin view');
              const qualified = { ...view, id: `plugin:${plugin.name}/${view.id}` };
              if (this.views.some(v => v.id === qualified.id)) throw Error(`Duplicate view: ${qualified.id}`);
              this.views.push(qualified);
              const remove = () => {
                const index = this.views.indexOf(qualified);
                if (index >= 0) this.views.splice(index, 1);
              };
              retained.push(remove);
              return remove;
            },
            request: async (path, init) => {
              if (!path.startsWith('/') || path.split('/').includes('..')) throw Error('Invalid plugin path');
              return (await this.request(`/v1/plugins/${plugin.name}${path}`, init)).json();
            },
            openNote: this.openNote,
            attachToChat: item => {
              const clean = attachmentOf(item);
              if (clean !== null) this.onAttachToChat(clean);
            },
          });
          if (dispose) retained.push(dispose);
          if (generation !== this.generation) {
            this.release(retained, plugin);
            return;
          }
          this.disposers.push(() => this.release(retained, plugin));
        } catch (error) {
          loaded = false;
          this.release(retained, plugin);
          plugin.error = error instanceof Error ? error.message : String(error);
        }
      }
      if (loaded) this.signature = signature;
      this.changed();
    } catch (error) {
      if (generation !== this.generation) return;
      this.clear();
      this.signature = '';
      this.error = error instanceof Error ? error.message : String(error);
      this.changed();
    } finally { this.refreshing = false; }
  }

  dispose(): void {
    this.generation++;
    this.clear();
    this.signature = '';
    this.changed();
  }
}
