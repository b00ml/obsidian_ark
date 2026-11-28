import { describe, expect, it } from 'vitest';
import { applyModelConfig, chatModelId, keyEnvFor, readModelSection, setEnvKey, setModelKey, testConnection, type ModelProfile } from '../modelConfig';

const profile: ModelProfile = {
  id: 'a',
  name: 'DS',
  apiBase: 'https://api.deepseek.com/',
  model: 'deepseek/deepseek-chat',
  apiKey: 'sk-test',
};

const BASE = [
  'vault = "."',
  '',
  '[model]',
  'chat = "openai/deepseek-flash"',
  'chat_api_base = "https://api.deepseek.com"',
  '',
  '[actions]',
  'auto_approve = []',
].join('\n');

describe('setModelKey', () => {
  it('replaces an existing key in place - never appends a duplicate', () => {
    const next = setModelKey(BASE, 'chat_api_base', 'https://mxzzz.xyz/v1');
    expect(next).not.toContain('https://api.deepseek.com');
    expect(next.match(/chat_api_base/g)).toHaveLength(1);
    expect(next).toContain('chat_api_base = "https://mxzzz.xyz/v1"');
    // the write stays inside [model]: [actions] still follows it
    expect(next.indexOf('chat_api_base = "https://mxzzz.xyz/v1"')).toBeLessThan(next.indexOf('[actions]'));
  });

  it('replaces a key whose line has no spaces around =', () => {
    const tight = BASE.replace('chat_api_base = "https://api.deepseek.com"', 'chat_api_base="https://api.deepseek.com"');
    const next = setModelKey(tight, 'chat_api_base', 'https://mxzzz.xyz/v1');
    expect(next.match(/chat_api_base/g)).toHaveLength(1);
  });

  it('adds a missing key before the next table', () => {
    const next = setModelKey(BASE, 'fast', 'openai/deepseek-chat');
    expect(next).toContain('fast = "openai/deepseek-chat"');
    expect(next.indexOf('fast =')).toBeGreaterThan(next.indexOf('chat_api_base'));
    expect(next.indexOf('fast =')).toBeLessThan(next.indexOf('[actions]'));
  });

  it('removes a key on an empty value', () => {
    const next = setModelKey(BASE, 'chat_api_base', '');
    expect(next).not.toContain('chat_api_base');
    expect(next).toContain('chat = "openai/deepseek-flash"');
  });

  it('creates the [model] table when the file has none', () => {
    const next = setModelKey('vault = "."\n', 'chat', 'openai/deepseek-flash');
    expect(next).toContain('[model]\nchat = "openai/deepseek-flash"');
  });
});

describe('readModelSection', () => {
  it('reads chat and api_base back, ignoring comments and other tables', () => {
    expect(readModelSection(BASE)).toEqual({ chat: 'openai/deepseek-flash', apiBase: 'https://api.deepseek.com' });
  });
});

describe('setEnvKey', () => {
  it('replaces an existing key and keeps the rest', () => {
    const env = setEnvKey('ARK_TOKEN=t\nOPENAI_API_KEY=old\n', 'OPENAI_API_KEY', 'new');
    expect(env).toContain('ARK_TOKEN=t');
    expect(env).toContain('OPENAI_API_KEY=new');
    expect(env.match(/OPENAI_API_KEY/g)).toHaveLength(1);
  });

  it('appends a missing key', () => {
    expect(setEnvKey('ARK_TOKEN=t\n', 'OPENAI_API_KEY', 'k')).toContain('OPENAI_API_KEY=k');
  });

  it('leaves the file alone on an empty value', () => {
    expect(setEnvKey('ARK_TOKEN=t\n', 'OPENAI_API_KEY', '')).toBe('ARK_TOKEN=t\n');
  });
});

describe('chatModelId / keyEnvFor', () => {
  it('prefixes bare model names as openai-compatible', () => {
    expect(chatModelId('gpt-4o-mini')).toBe('openai/gpt-4o-mini');
    expect(chatModelId('deepseek/deepseek-chat')).toBe('deepseek/deepseek-chat');
    expect(chatModelId('  ')).toBe('');
  });

  it('maps the provider prefix to the key env var', () => {
    expect(keyEnvFor('deepseek/deepseek-chat')).toBe('DEEPSEEK_API_KEY');
    expect(keyEnvFor('anthropic/claude')).toBe('ANTHROPIC_API_KEY');
    expect(keyEnvFor('qwen-plus')).toBe('OPENAI_API_KEY');
  });
});

describe('applyModelConfig', () => {
  it('writes model, base and key', () => {
    const out = applyModelConfig('', '', profile);
    expect(out.toml).toContain('chat = "deepseek/deepseek-chat"');
    expect(out.toml).toContain('chat_api_base = "https://api.deepseek.com/"');
    expect(out.env).toContain('DEEPSEEK_API_KEY=sk-test');
  });

  it('applying twice over an existing config is idempotent - the old bug appended a second pair', () => {
    const mxds: ModelProfile = { id: 'mxds', name: 'mxds', apiBase: 'https://mxzzz.xyz/v1', model: 'deepseek-flash', apiKey: 'sk-test' };
    const once = applyModelConfig(BASE, 'ARK_TOKEN=t\nOPENAI_API_KEY=old\n', mxds);
    const twice = applyModelConfig(once.toml, once.env, mxds);
    expect(twice.toml.match(/chat_api_base/g)).toHaveLength(1);
    expect(twice.toml.match(/chat =/g)).toHaveLength(1);
    expect(twice.env.match(/OPENAI_API_KEY/g)).toHaveLength(1);
    expect(twice.toml).toContain('chat_api_base = "https://mxzzz.xyz/v1"');
  });
});

describe('testConnection', () => {
  it('rejects missing fields without calling out', async () => {
    const post = async () => {
      throw new Error('should not be called');
    };
    expect(await testConnection({ ...profile, apiKey: '' }, post)).toMatch(/API Key/);
  });

  it('posts a 1-token request and reports success', async () => {
    let seen: { url: string; body: string; auth: string } | null = null;
    const err = await testConnection(profile, async (url, headers, body) => {
      seen = { url, body, auth: headers.Authorization! };
      return { status: 200, text: '{}' };
    });
    expect(err).toBeNull();
    expect(seen!.url).toBe('https://api.deepseek.com/chat/completions');
    expect(seen!.auth).toBe('Bearer sk-test');
    expect(JSON.parse(seen!.body)).toMatchObject({ model: 'deepseek-chat', max_tokens: 1 });
  });

  it('reports HTTP errors and thrown errors', async () => {
    expect(await testConnection(profile, async () => ({ status: 401, text: 'bad key' }))).toBe('HTTP 401: bad key');
    expect(
      await testConnection(profile, async () => {
        throw new Error('ENOTFOUND');
      }),
    ).toBe('ENOTFOUND');
  });
});
