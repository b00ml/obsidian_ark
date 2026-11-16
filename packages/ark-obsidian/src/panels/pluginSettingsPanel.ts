/** Plugin-declared settings, rendered from the host's GET /settings and saved through PUT.
 *
 * The server owns the declarations and the values (a plain frontmatter note in the plugin's
 * own data directory); this panel only shows controls of the declared types and sends the
 * changed values back. No second credentials or connection form lives here.
 */
import type { PluginViews } from '../pluginViews';

export interface SettingDeclaration {
  key: string;
  type: 'string' | 'number' | 'boolean';
  default: string | number | boolean;
  description: string;
}

interface SettingsState {
  settings: Record<string, string | number | boolean>;
  declarations: SettingDeclaration[];
  note: string | null;
}

const asText = (error: unknown): string => (error instanceof Error ? error.message : String(error));

const inputType = (type: SettingDeclaration['type']): string =>
  ({ string: 'text', number: 'number', boolean: 'checkbox' })[type];

/** One section with a block per settings-declaring enabled plugin. */
export async function renderPluginSettings(host: HTMLElement, views: PluginViews): Promise<void> {
  host.empty();
  host.createEl('h3', { text: '插件设置' });
  const declared = views.statuses.filter(status => status.state === 'enabled' && status.settings);
  if (!declared.length) {
    host.createEl('p', { text: '已启用的插件没有声明设置项。' });
    return;
  }
  for (const status of declared) {
    await renderBlock(host.createDiv({ cls: 'ark-plugin-settings', attr: { 'data-plugin': status.name } }),
      status.name, views);
  }
}

async function renderBlock(block: HTMLElement, name: string, views: PluginViews): Promise<void> {
  const path = `/v1/plugins/${name}/settings`;
  try {
    renderControls(block, name, path, await views.fetchJson(path) as SettingsState, views);
  } catch (error) {
    block.empty();
    block.createEl('h4', { text: name });
    block.createEl('p', { cls: 'ark-plugin-settings-error', text: asText(error) });
  }
}

function renderControls(
  block: HTMLElement, name: string, path: string, state: SettingsState, views: PluginViews,
): void {
  block.empty();
  block.createEl('h4', { text: name });
  block.createEl('p', { text: state.note ? `设置笔记：${state.note}` : '设置笔记尚未创建，保存后创建。' });

  const controls = new Map<string, { input: HTMLInputElement; declaration: SettingDeclaration }>();
  for (const declaration of state.declarations) {
    const id = `ark-setting-${name}-${declaration.key}`;
    const row = block.createDiv({ cls: 'ark-plugin-setting' });
    row.createEl('label', { text: declaration.key, attr: { for: id } });
    const input = row.createEl('input', { attr: { id, type: inputType(declaration.type) } }) as HTMLInputElement;
    if (declaration.type === 'boolean') input.checked = state.settings[declaration.key] === true;
    else input.value = String(state.settings[declaration.key] ?? '');
    controls.set(declaration.key, { input, declaration });
    row.createSpan({ text: declaration.description, cls: 'ark-plugin-setting-hint' });
  }

  const error = block.createEl('p', { cls: 'ark-plugin-settings-error' });
  const save = block.createEl('button', { text: '保存', attr: { type: 'button' } }) as HTMLButtonElement;
  save.disabled = true;

  const collect = (): Record<string, string | number | boolean> | string => {
    const updates: Record<string, string | number | boolean> = {};
    for (const [key, { input, declaration }] of controls) {
      if (declaration.type === 'boolean') {
        if (input.checked !== (state.settings[key] === true)) updates[key] = input.checked;
      } else if (declaration.type === 'number') {
        const value = Number(input.value);
        if (input.value === '' || !Number.isFinite(value)) return `${key} 必须是数字`;
        if (value !== state.settings[key]) updates[key] = value;
      } else if (input.value !== state.settings[key]) {
        updates[key] = input.value;
      }
    }
    return updates;
  };

  for (const { input } of controls.values()) {
    input.addEventListener('change', () => { save.disabled = false; });
  }
  save.onclick = async () => {
    const updates = collect();
    if (typeof updates === 'string') {
      error.setText(updates);
      return;
    }
    error.setText('');
    if (!Object.keys(updates).length) {
      save.disabled = true;
      return;
    }
    try {
      const saved = await views.fetchJson(path, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(updates),
      }) as SettingsState;
      renderControls(block, name, path, saved, views); // resync values and the note path from the response
    } catch (saveError) {
      error.setText(asText(saveError));
    }
  };
}
