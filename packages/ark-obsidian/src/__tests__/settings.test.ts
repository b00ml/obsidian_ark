import { describe, expect, it } from 'vitest';
import {
  type ArkSettings,
  DEFAULT_SETTINGS,
  TOKEN_SYNC_NOTICE,
  connectionProblem,
  mcpUrl,
  mergeSettings,
  settingsProblem,
} from '../settings';

describe('settings', () => {
  it('defaults to the local ark serve address with no token', () => {
    expect(DEFAULT_SETTINGS).toEqual({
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
      // 划词浮条: on by default, because the bar is the only discovery path for its four
      // actions (the right-click menu and Mod+Shift+M stay available either way).
      selectionBar: true,
    });
  });

  it('fills missing saved fields from the defaults', () => {
    expect(mergeSettings({ token: 'abc' })).toEqual({ ...DEFAULT_SETTINGS, token: 'abc' });
    expect(mergeSettings(null)).toEqual(DEFAULT_SETTINGS);
  });

  it('keeps saved theme preset and accent from older or newer data', () => {
    expect(mergeSettings({ themePreset: 'paper', accentColor: '#8b7cf6' })).toMatchObject({
      themePreset: 'paper',
      accentColor: '#8b7cf6',
    });
  });

  it('defaults the selection bar on, including for a data.json written before it existed', () => {
    // An older data.json simply has no key; it must read as "on", not as "off".
    const saved = (data: Record<string, unknown>) => data as Partial<ArkSettings>;
    expect(mergeSettings({ token: 'abc' }).selectionBar).toBe(true);
    expect(mergeSettings(saved({ selectionBar: false })).selectionBar).toBe(false);
    // Anything hand-edited into the file that is not `false` cannot silently remove the bar.
    expect(mergeSettings(saved({ selectionBar: 'false' })).selectionBar).toBe(true);
    expect(mergeSettings(saved({ selectionBar: 0 })).selectionBar).toBe(true);
  });

  it('falls back to host / no accent for saved theme values of the wrong shape', () => {
    // loadData() hands back untyped JSON; cast models the real (untrusted) wire shape.
    const saved = (data: Record<string, unknown>) => data as Partial<ArkSettings>;
    expect(mergeSettings(saved({ themePreset: 'banana' })).themePreset).toBe('host');
    expect(mergeSettings(saved({ themePreset: 42 })).themePreset).toBe('host');
    expect(mergeSettings(saved({ accentColor: 'red' })).accentColor).toBe('');
    expect(mergeSettings(saved({ accentColor: '#12345' })).accentColor).toBe('');
    expect(mergeSettings(saved({ accentColor: 7 })).accentColor).toBe('');
    // Valid input is normalized so what is persisted stays canonical.
    expect(mergeSettings(saved({ accentColor: '#ABC' })).accentColor).toBe('#aabbcc');
  });

  it('builds the MCP endpoint from the address, ignoring trailing slashes', () => {
    expect(mcpUrl('http://127.0.0.1:8650')).toBe('http://127.0.0.1:8650/mcp');
    expect(mcpUrl(' http://host:1/// ')).toBe('http://host:1/mcp');
  });

  it('warns that the token syncs with .obsidian/', () => {
    expect(TOKEN_SYNC_NOTICE).toContain('.obsidian');
  });
});

describe('connectionProblem', () => {
  const settings = (overrides: Partial<ArkSettings>): ArkSettings => ({ ...DEFAULT_SETTINGS, ...overrides });

  it('asks for a token when none is set', () => {
    expect(connectionProblem(new Error('x'), settings({ serverUrl: 'http://a', token: '' }))).toMatch(/token/i);
  });

  it('explains a rejected token', () => {
    const err = Object.assign(new Error('Streamable HTTP error: 401 Unauthorized'), { code: 401 });
    expect(connectionProblem(err, settings({ serverUrl: 'http://a', token: 't' }))).toMatch(/token.*(rejected|wrong|incorrect)/i);
  });

  it('explains a refused connection with the address', () => {
    const err = new TypeError('fetch failed');
    expect(connectionProblem(err, settings({ serverUrl: 'http://127.0.0.1:8650', token: 't' }))).toMatch(
      /ark serve.*http:\/\/127\.0\.0\.1:8650/s,
    );
  });

  it('flags an address that is not a URL', () => {
    expect(connectionProblem(new Error('x'), settings({ serverUrl: 'not a url', token: 't' }))).toMatch(/address/i);
  });

  it('reports no problem for valid settings when only checking the settings', () => {
    expect(settingsProblem(settings({ serverUrl: 'http://127.0.0.1:8650', token: 't' }))).toBeNull();
  });
});
