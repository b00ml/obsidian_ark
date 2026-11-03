import { describe, expect, it } from 'vitest';
import { applyModelConfig, chatModelId, keyEnvFor, testConnection, type ModelProfile } from '../modelConfig';

const profile: ModelProfile = {
  id: 'a',
  name: 'DS',
  apiBase: 'https://api.deepseek.com/',
  model: 'deepseek/deepseek-chat',
  apiKey: 'sk-test',
};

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
