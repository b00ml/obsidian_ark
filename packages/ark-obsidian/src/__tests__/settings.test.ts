import { describe, expect, it } from 'vitest';
import { DEFAULT_SETTINGS, TOKEN_SYNC_NOTICE, connectionProblem, mcpUrl, mergeSettings } from '../settings';

describe('settings', () => {
  it('defaults to the local ark serve address with no token', () => {
    expect(DEFAULT_SETTINGS).toEqual({ serverUrl: 'http://127.0.0.1:8650', token: '' });
  });

  it('fills missing saved fields from the defaults', () => {
    expect(mergeSettings({ token: 'abc' })).toEqual({ serverUrl: 'http://127.0.0.1:8650', token: 'abc' });
    expect(mergeSettings(null)).toEqual(DEFAULT_SETTINGS);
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
  it('asks for a token when none is set', () => {
    expect(connectionProblem(new Error('x'), { serverUrl: 'http://a', token: '' })).toMatch(/token/i);
  });

  it('explains a rejected token', () => {
    const err = Object.assign(new Error('Streamable HTTP error: 401 Unauthorized'), { code: 401 });
    expect(connectionProblem(err, { serverUrl: 'http://a', token: 't' })).toMatch(/token.*(rejected|wrong|incorrect)/i);
  });

  it('explains a refused connection with the address', () => {
    const err = new TypeError('fetch failed');
    expect(connectionProblem(err, { serverUrl: 'http://127.0.0.1:8650', token: 't' })).toMatch(
      /ark serve.*http:\/\/127\.0\.0\.1:8650/s,
    );
  });

  it('flags an address that is not a URL', () => {
    expect(connectionProblem(new Error('x'), { serverUrl: 'not a url', token: 't' })).toMatch(/address/i);
  });
});
