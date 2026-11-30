import type { ModelProfile } from './modelConfig';
import { normalizeAccent, normalizePreset, type ArkThemePreset } from '../../ark-ui/src/index';

export interface ArkSettings {
  serverUrl: string;
  token: string;
  /** Model to use for chat completions (e.g. "deepseek-flash"). Synced from active profile. */
  model: string;
  /** ark project directory (contains pyproject.toml); used as cwd when starting serve. */
  projectDir: string;
  /** Python executable used to run `uv`; blank = `python` on PATH. */
  pythonExe: string;
  /** Saved model configurations; `activeProfileId` is the one last applied to ark.toml / .env. */
  profiles: ModelProfile[];
  activeProfileId: string;
  /** The conversation that was open last, so the drawer can point at it. Empty = none. */
  lastSessionId: string;
  /** Restrained theme preset for Ark panels; `host` (the default) overrides nothing. */
  themePreset: ArkThemePreset;
  /** Optional accent override as `#rrggbb`; empty string = preset/host default. */
  accentColor: string;
  /**
   * Show the selection bar when text is selected in Live Preview.
   *
   * On by default, because the bar is the only discovery path for the four actions. Off still
   * leaves both other entry points working — the editor's right-click menu and `Mod+Shift+M`.
   */
  selectionBar: boolean;
}

export const DEFAULT_SETTINGS: ArkSettings = {
  serverUrl: 'http://127.0.0.1:8650',
  token: '',
  model: 'deepseek-flash',
  projectDir: '',
  pythonExe: '',
  profiles: [],
  activeProfileId: '',
  lastSessionId: '',
  themePreset: 'host',
  accentColor: '',
  selectionBar: true,
};

export const TOKEN_SYNC_NOTICE =
  'The token is saved in this plugin\'s data file under .obsidian/, so it syncs with the rest of .obsidian/ ' +
  '(for example Obsidian Sync or a git-tracked vault). Keep .obsidian/ out of anything you share.';

export function mergeSettings(saved: Partial<ArkSettings> | null | undefined): ArkSettings {
  const merged = { ...DEFAULT_SETTINGS, ...(saved ?? {}) };
  // Saved data of any shape must end in a safe theme: an unknown preset or colour string
  // falls back to host / no override instead of reaching the DOM as garbage.
  merged.themePreset = normalizePreset(merged.themePreset);
  merged.accentColor = normalizeAccent(merged.accentColor) ?? '';
  // A data.json written before this field existed has no key at all, and one edited by hand may
  // hold anything: only a real `false` turns the bar off, so the default stays "on".
  merged.selectionBar = merged.selectionBar !== false;
  return merged;
}

export function mcpUrl(serverUrl: string): string {
  return `${serverUrl.trim().replace(/\/+$/, '')}/mcp`;
}

/** What is wrong with the settings themselves (address, token), ignoring any connection error. */
export function settingsProblem(settings: ArkSettings): string | null {
  try {
    new URL(settings.serverUrl.trim());
  } catch {
    return `The ark serve address "${settings.serverUrl}" is not a valid URL. Check the address in Ark settings.`;
  }
  if (!settings.token.trim()) {
    return 'No token set. Paste the ark serve token into Ark settings.';
  }
  return null;
}

/** A message telling the user what to fix after a failed connection to `ark serve`. */
export function connectionProblem(error: unknown, settings: ArkSettings): string {
  const problem = settingsProblem(settings);
  if (problem) return problem;
  const message = error instanceof Error ? error.message : String(error);
  const code = (error as { code?: unknown } | null)?.code;
  if (code === 401 || code === 403 || /\b(401|403)\b|unauthori[sz]ed|forbidden/i.test(message)) {
    return 'ark serve rejected the token (wrong or expired). Check the token in Ark settings.';
  }
  return `Cannot reach ark serve at ${settings.serverUrl}. Start it with \`ark serve\` and check the address in Ark settings. (${message})`;
}
