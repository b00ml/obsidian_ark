import { Notice, Setting, requestUrl } from 'obsidian';
import { ACCENT_PALETTE, normalizeAccent, normalizePreset } from '../../../ark-ui/src/index';
import type ArkPlugin from '../main';
import { applyModelConfig, testConnection, type ModelProfile } from '../modelConfig';
import { isServeRunning, serveHealthy, startServe, stopServe, stopNotRunningCopy } from '../serverControl';
import { renderPluginSettings } from './pluginSettingsPanel';

// Obsidian plugin environment — must use require() for Node.js built-ins
declare const require: (id: string) => any;
const { readFileSync, writeFileSync } = require('fs') as typeof import('fs');

/** Save the theme fields and re-apply them to every open Ark view immediately. */
async function applyThemeSetting(plugin: ArkPlugin, mutate: () => void): Promise<void> {
  mutate();
  await plugin.saveSettings();
  plugin.applyThemeToMainViews();
}

export function renderSettingsPanel(container: Element, plugin: ArkPlugin): void {
  const panel = container.createDiv({ cls: 'ark-settings-panel' });
  const header = panel.createDiv({ cls: 'ark-panel-header' });
  header.createEl('h2', { text: '设置' });

  // Appearance: compact preset picker + optional accent + reset. `host` (default) writes
  // nothing, so the user's Obsidian theme stays untouched unless they opt in.
  const appearanceSection = panel.createDiv({ cls: 'ark-settings-section' });
  appearanceSection.createEl('h3', { text: '外观' });

  new Setting(appearanceSection)
    .setName('主题预设')
    .setDesc('「跟随宿主」不改动 Obsidian 原生主题；其余预设仅作用于 Ark 面板。')
    .addDropdown((dd) => {
      dd.addOption('host', '跟随宿主');
      dd.addOption('neutral', '中性');
      dd.addOption('paper', '暖纸张');
      dd.addOption('contrast', '高对比');
      dd.setValue(plugin.settings.themePreset);
      dd.onChange(async (value) => {
        await applyThemeSetting(plugin, () => {
          plugin.settings.themePreset = normalizePreset(value);
        });
      });
    });

  // The restrained palette from `ark-ui` as one-click swatches ahead of the custom picker:
  // the same save + instant-apply path, and `aria-pressed` marks whichever colour is current.
  let swatchRow: HTMLElement | null = null;
  const markActiveSwatch = (): void => {
    if (swatchRow === null) return;
    const current = normalizeAccent(plugin.settings.accentColor);
    for (const button of swatchRow.querySelectorAll<HTMLButtonElement>('button.ark-accent-swatch')) {
      button.setAttribute('aria-pressed', String(normalizeAccent(button.style.getPropertyValue('--ark-swatch-color')) === current));
    }
  };

  const accentSetting = new Setting(appearanceSection)
    .setName('强调色')
    .setDesc('可选。留空则使用当前预设的默认强调色。')
    .addColorPicker((cp) => {
      cp.setValue(plugin.settings.accentColor || '#4f8a8b');
      cp.onChange(async (value) => {
        await applyThemeSetting(plugin, () => {
          plugin.settings.accentColor = normalizeAccent(value) ?? '';
        });
        markActiveSwatch();
      });
    })
    .addButton((btn) => {
      btn.setButtonText('清除强调色').onClick(async () => {
        await applyThemeSetting(plugin, () => {
          plugin.settings.accentColor = '';
        });
        markActiveSwatch();
      });
    });

  swatchRow = accentSetting.controlEl.createDiv({ cls: 'ark-accent-swatches' });
  swatchRow.setAttribute('role', 'group');
  swatchRow.setAttribute('aria-label', '预设强调色');
  for (const swatch of ACCENT_PALETTE) {
    const button = swatchRow.createEl('button', {
      cls: 'ark-accent-swatch',
      attr: { type: 'button', title: swatch.label, 'aria-label': `强调色 ${swatch.label}` },
    });
    button.style.setProperty('--ark-swatch-color', swatch.value);
    button.onclick = async () => {
      await applyThemeSetting(plugin, () => {
        plugin.settings.accentColor = normalizeAccent(swatch.value) ?? '';
      });
      markActiveSwatch();
    };
  }
  markActiveSwatch();

  // 划词浮条: turning the automatic bar off leaves both other entry points working (the
  // editor's right-click menu and Mod+Shift+M), so this is a preference about noise, not a
  // switch that removes the feature. Saved with `saveData` rather than `saveSettings`: the
  // latter also drops the MCP client and reloads every plugin view, which is far too much for
  // one boolean (`rememberSession` sets the same precedent).
  const selectionSection = panel.createDiv({ cls: 'ark-settings-section' });
  selectionSection.createEl('h3', { text: '划词批注' });
  new Setting(selectionSection)
    .setName('划词自动显示快捷浮条')
    .setDesc('关闭后划选不再自动弹出操作条；右键菜单与 Mod+Shift+M 仍可记录批注。')
    .addToggle((toggle) => {
      toggle.setValue(plugin.settings.selectionBar).onChange(async (value) => {
        plugin.settings.selectionBar = value;
        await plugin.saveOnly();
        // A bar already on screen belongs to the old setting; drop it now instead of at the
        // next selection change.
        if (!value) plugin.hideSelectionBar();
      });
    });

  const pluginsSection = panel.createDiv({ cls: 'ark-settings-section' });
  pluginsSection.createEl('h3', { text: '插件' });
  pluginsSection.createEl('p', { text: '插件与 Ark 在同一进程运行，拥有相同权限。请仅启用已审查的代码。' });
  pluginsSection.createEl('p', { text: '在 ark.toml 的 [plugins] enabled 列表中启用或停用插件，重启服务器后生效。' });
  const pluginList = pluginsSection.createDiv();
  const showPlugins = () => {
    pluginList.empty();
    if (plugin.pluginViews.error) pluginList.createEl('p', { text: plugin.pluginViews.error });
    for (const status of plugin.pluginViews.statuses) {
      pluginList.createEl('p', { text: `${status.name} ${status.version}: ${status.state}${status.error ? ' · ' + status.error : ''}` });
    }
  };
  showPlugins();
  // Plugin-declared settings, one block per declaring plugin; the catalog refresh also
  // refreshes these because enabling/disabling changes which blocks exist.
  const pluginSettingsSection = panel.createDiv({ cls: 'ark-settings-section' });
  const renderDeclaredSettings = () => { void renderPluginSettings(pluginSettingsSection, plugin.pluginViews); };
  renderDeclaredSettings();
  pluginsSection.createEl('button', { text: '刷新插件状态' }).onclick = async () => {
    await plugin.pluginViews.refresh();
    showPlugins();
    renderDeclaredSettings();
  };

  // Server section
  const serverSection = panel.createDiv({ cls: 'ark-settings-section' });
  serverSection.createEl('h3', { text: '服务器控制' });

  new Setting(serverSection)
    .setName('Ark 项目目录')
    .setDesc('ark-v2 项目根目录路径（用于 `uv run`）。例如: E:\\vibe_coding\\ark-v2\\main')
    .addText((text) =>
      text
        .setPlaceholder('E:\\vibe_coding\\ark-v2\\main')
        .setValue(plugin.settings.projectDir)
        .onChange(async (value) => {
          plugin.settings.projectDir = value.trim();
          await plugin.saveSettings();
        }),
    );

  new Setting(serverSection)
    .setName('Python 可执行文件')
    .setDesc('包含 `uv` 的 python 可执行文件路径。留空使用 PATH 中的 python。')
    .addText((text) =>
      text
        .setPlaceholder('python')
        .setValue(plugin.settings.pythonExe)
        .onChange(async (value) => {
          plugin.settings.pythonExe = value.trim();
          await plugin.saveSettings();
        }),
    );

  new Setting(serverSection)
    .setName('服务器 URL')
    .setDesc('ark serve 监听的地址。')
    .addText((text) =>
      text
        .setValue(plugin.settings.serverUrl)
        .onChange(async (value) => {
          plugin.settings.serverUrl = value.trim();
          await plugin.saveSettings();
        }),
    );

  const statusContainer = serverSection.createDiv({ cls: 'ark-server-status' });
  const statusBadge = statusContainer.createEl('span', { cls: 'ark-status-badge', text: '检查中...' });

  const controlContainer = serverSection.createDiv({ cls: 'ark-server-control' });
  const startBtn = controlContainer.createEl('button', { cls: ['ark-btn', 'ark-btn-secondary'], text: '启动服务器' });
  const stopBtn = controlContainer.createEl('button', { cls: ['ark-btn', 'ark-btn-secondary'], text: '停止服务器' });

  async function refreshStatus(): Promise<boolean> {
    const vaultPath = (plugin.app.vault.adapter as unknown as { basePath: string }).basePath;
    const running = isServeRunning(vaultPath);
    const healthy = await serveHealthy(plugin.settings.serverUrl, plugin.settings.token);

    if (running && healthy) {
      statusBadge.setText('运行中');
      statusBadge.className = 'ark-status-badge ark-status-ok';
    } else if (running && !healthy) {
      statusBadge.setText('启动中...');
      statusBadge.className = 'ark-status-badge';
    } else if (!running && healthy) {
      statusBadge.setText('外部服务');
      statusBadge.className = 'ark-status-badge ark-status-ok';
    } else {
      statusBadge.setText('已停止');
      statusBadge.className = 'ark-status-badge';
    }

    // A healthy external serve also blocks starting: a second `ark serve` on the same vault
    // dies on the instance lock, which looks like "已启动" followed by a silent exit.
    startBtn.disabled = healthy;
    stopBtn.disabled = !running && !healthy; // Can stop if running OR if external healthy
    return healthy;
  }

  void refreshStatus();

  startBtn.onclick = async () => {
    if (!plugin.settings.projectDir.trim()) {
      new Notice('请先设置 Ark 项目目录。');
      return;
    }
    if (await refreshStatus()) {
      new Notice('ark serve 已经在运行，无需再次启动。');
      return;
    }
    const vaultPath = (plugin.app.vault.adapter as unknown as { basePath: string }).basePath;
    try {
      const outcome = await startServe({
        projectDir: plugin.settings.projectDir,
        python: plugin.settings.pythonExe || 'python',
        vaultPath,
        token: plugin.settings.token,
        serverUrl: plugin.settings.serverUrl,
      });

      if (outcome.status === 'failed') {
        new Notice(`ark serve 启动失败：\n${outcome.detail}`, 20000);
        await refreshStatus();
        return;
      }

      if (outcome.token !== plugin.settings.token) {
        plugin.settings.token = outcome.token;
        void plugin.saveSettings();
      }
      new Notice(
        outcome.status === 'already-running'
          ? 'ark serve 已在运行，已接管（未启动新实例）。'
          : 'ark serve 已就绪。',
      );
      await refreshStatus();
    } catch (error) {
      new Notice(`启动失败: ${error instanceof Error ? error.message : String(error)}`);
    }
  };

  stopBtn.onclick = async () => {
    const vaultPath = (plugin.app.vault.adapter as unknown as { basePath: string }).basePath;
    try {
      const outcome = await stopServe(vaultPath);
      if (outcome.status === 'refused') {
        // Nothing was killed; the reason names the pid and what did not match.
        new Notice(`未停止：${outcome.detail}`, 20000);
      } else if (outcome.status === 'stopped') {
        new Notice(`ark serve 已停止（pid ${outcome.pid}）。`);
      } else {
        // "Not running" covers two very different situations: nothing is serving the vault,
        // or a script-started instance is serving it without the panel's records. The health
        // probe tells them apart, so the copy never sends the user hunting a live service.
        const alive = await serveHealthy(plugin.settings.serverUrl, plugin.settings.token);
        new Notice(stopNotRunningCopy(alive), 20000);
      }
      await refreshStatus();
    } catch (error) {
      new Notice(`停止失败: ${error instanceof Error ? error.message : String(error)}`);
    }
  };

  // Token section
  const tokenSection = panel.createDiv({ cls: 'ark-settings-section' });
  tokenSection.createEl('h3', { text: '认证' });

  new Setting(tokenSection)
    .setName('Token')
    .setDesc('.env 中的 ARK_TOKEN（或生成一个）。如果 vault 被 git 跟踪，会与 .obsidian/ 同步。')
    .addText((text) =>
      text
        .setValue(plugin.settings.token)
        .onChange(async (value) => {
          plugin.settings.token = value.trim();
          await plugin.saveSettings();
        }),
    );

  // Model config section
  const modelSection = panel.createDiv({ cls: 'ark-settings-section' });
  modelSection.createEl('h3', { text: '模型配置' });

  renderProfiles(modelSection, plugin);
}

function emptyProfile(): ModelProfile {
  return { id: `p${Date.now().toString(36)}`, name: '', apiBase: '', model: '', apiKey: '' };
}

/** Write the profile's model/base into ark.toml and its key into .env (serve must be restarted to pick it up). */
function writeProfileToVault(plugin: ArkPlugin, p: ModelProfile): void {
  const vaultPath = (plugin.app.vault.adapter as unknown as { basePath: string }).basePath;
  const tomlPath = `${vaultPath}/ark.toml`;
  const envPath = `${vaultPath}/.env`;
  let tomlText = '';
  let envText = '';
  try {
    tomlText = readFileSync(tomlPath, 'utf-8');
  } catch {
    // create new
  }
  try {
    envText = readFileSync(envPath, 'utf-8');
  } catch {
    // create new
  }
  const out = applyModelConfig(tomlText, envText, p);
  writeFileSync(tomlPath, out.toml, 'utf-8');
  writeFileSync(envPath, out.env, 'utf-8');
}

function renderProfiles(section: HTMLElement, plugin: ArkPlugin): void {
  section.empty();
  section.createEl('h3', { text: '模型配置' });

  const s = plugin.settings;
  const saved = s.profiles.find((p) => p.id === s.activeProfileId);
  const draft: ModelProfile = saved ? { ...saved } : emptyProfile();

  new Setting(section)
    .setName('已保存的配置')
    .setDesc('选择后立即切换并写入 ark.toml 和 .env，需重启服务器生效。')
    .addDropdown((dd) => {
      dd.addOption('', '（新建）');
      for (const p of s.profiles) dd.addOption(p.id, p.name || p.model || p.id);
      dd.setValue(saved ? saved.id : '');
      dd.onChange(async (id) => {
        const target = s.profiles.find((p) => p.id === id);
        if (target) {
          try {
            writeProfileToVault(plugin, target);
            s.activeProfileId = id;
            s.model = target.model;
            await plugin.saveSettings();
            new Notice(`已切换到「${target.name || target.model}」，请重启服务器。`);
          } catch (error) {
            new Notice(`切换失败: ${error instanceof Error ? error.message : String(error)}`);
          }
        } else {
          s.activeProfileId = '';
          await plugin.saveSettings();
        }
        renderProfiles(section, plugin);
      });
    });

  new Setting(section).setName('显示名称').addText((t) =>
    t.setValue(draft.name).onChange((v) => {
      draft.name = v.trim();
    }),
  );
  new Setting(section)
    .setName('BASE URL')
    .setDesc('例如 https://api.deepseek.com')
    .addText((t) =>
      t.setValue(draft.apiBase).onChange((v) => {
        draft.apiBase = v.trim();
      }),
    );
  new Setting(section)
    .setName('模型')
    .setDesc('例如 deepseek-chat；可写 provider/模型 形式，如 deepseek/deepseek-chat')
    .addText((t) =>
      t.setValue(draft.model).onChange((v) => {
        draft.model = v.trim();
      }),
    );
  new Setting(section).setName('API Key').addText((t) => {
    t.inputEl.type = 'password';
    t.setValue(draft.apiKey).onChange((v) => {
      draft.apiKey = v.trim();
    });
  });

  new Setting(section)
    .addButton((btn) =>
      btn.setButtonText('测试连接').onClick(async () => {
        new Notice('测试中...');
        const err = await testConnection(draft, async (url, headers, body) => {
          const r = await requestUrl({ url, method: 'POST', headers, body, throw: false });
          return { status: r.status, text: r.text };
        });
        new Notice(err ? `连接失败: ${err}` : '连接成功');
      }),
    )
    .addButton((btn) =>
      btn
        .setButtonText('保存并应用')
        .setCta()
        .onClick(async () => {
          if (!draft.apiBase || !draft.model || !draft.apiKey) {
            new Notice('请填写 BASE URL、模型和 API Key');
            return;
          }
          try {
            writeProfileToVault(plugin, draft);
            const idx = s.profiles.findIndex((p) => p.id === draft.id);
            if (idx >= 0) s.profiles[idx] = { ...draft };
            else s.profiles.push({ ...draft });
            s.activeProfileId = draft.id;
            s.model = draft.model;
            await plugin.saveSettings();
            new Notice('已保存并写入 ark.toml 和 .env，请重启服务器。');
            renderProfiles(section, plugin);
          } catch (error) {
            new Notice(`应用失败: ${error instanceof Error ? error.message : String(error)}`);
          }
        }),
    )
    .addButton((btn) =>
      btn.setButtonText('删除').onClick(async () => {
        if (!s.profiles.some((p) => p.id === draft.id)) return;
        s.profiles = s.profiles.filter((p) => p.id !== draft.id);
        if (s.activeProfileId === draft.id) s.activeProfileId = '';
        await plugin.saveSettings();
        renderProfiles(section, plugin);
      }),
    );
}
