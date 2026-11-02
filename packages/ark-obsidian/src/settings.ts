export interface ArkSettings {
  serverUrl: string;
  token: string;
}

export const DEFAULT_SETTINGS: ArkSettings = {
  serverUrl: 'http://127.0.0.1:8650',
  token: '',
};

export const TOKEN_SYNC_NOTICE =
  'The token is saved in this plugin\'s data file under .obsidian/, so it syncs with the rest of .obsidian/ ' +
  '(for example Obsidian Sync or a git-tracked vault). Keep .obsidian/ out of anything you share.';

export function mergeSettings(saved: Partial<ArkSettings> | null | undefined): ArkSettings {
  return { ...DEFAULT_SETTINGS, ...(saved ?? {}) };
}

export function mcpUrl(serverUrl: string): string {
  return `${serverUrl.trim().replace(/\/+$/, '')}/mcp`;
}

/** A message telling the user what to fix after a failed connection to `ark serve`. */
export function connectionProblem(error: unknown, settings: ArkSettings): string {
  try {
    new URL(settings.serverUrl.trim());
  } catch {
    return `The ark serve address "${settings.serverUrl}" is not a valid URL. Check the address in Ark settings.`;
  }
  if (!settings.token.trim()) {
    return 'No token set. Paste the ark serve token into Ark settings.';
  }
  const message = error instanceof Error ? error.message : String(error);
  const code = (error as { code?: unknown } | null)?.code;
  if (code === 401 || code === 403 || /\b(401|403)\b|unauthori[sz]ed|forbidden/i.test(message)) {
    return 'ark serve rejected the token (wrong or expired). Check the token in Ark settings.';
  }
  return `Cannot reach ark serve at ${settings.serverUrl}. Start it with \`ark serve\` and check the address in Ark settings. (${message})`;
}
