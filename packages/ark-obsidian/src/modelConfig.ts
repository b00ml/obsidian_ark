/** Edit the vault's ark.toml `[model]` section and `.env` API key from the plugin settings. */

/** A saved model configuration: the four fields the user edits. */
export interface ModelProfile {
  id: string;
  name: string;
  apiBase: string;
  model: string;
  apiKey: string;
}

/** Known litellm provider prefixes and the env var litellm reads their key from. */
const KEY_ENV: Record<string, string> = {
  deepseek: 'DEEPSEEK_API_KEY',
  anthropic: 'ANTHROPIC_API_KEY',
  openai: 'OPENAI_API_KEY',
};

/** litellm model id: a bare name is treated as OpenAI-compatible (`openai/<name>`); `provider/name` is kept. */
export function chatModelId(model: string): string {
  const m = model.trim();
  if (!m) return '';
  return m.includes('/') ? m : `openai/${m}`;
}

export function keyEnvFor(model: string): string {
  const prefix = chatModelId(model).split('/')[0]!;
  return KEY_ENV[prefix] ?? 'OPENAI_API_KEY';
}

/** Replace (or add) `key = "value"` inside `[model]`; an empty value removes the line. */
export function setModelKey(toml: string, key: string, value: string): string {
  const lines = toml.split(/\r?\n/);
  const start = lines.findIndex((l) => l.trim() === '[model]');
  const line = `${key} = ${JSON.stringify(value)}`;
  if (start < 0) {
    if (!value) return toml;
    const base = toml.replace(/\s*$/, '');
    return `${base}${base ? '\n\n' : ''}[model]\n${line}\n`;
  }
  let end = lines.length;
  for (let i = start + 1; i < lines.length; i++) {
    if (/^\s*\[/.test(lines[i]!)) { end = i; break; }
  }
  // Match the key by parsing each line's leading identifier, not by building a RegExp from a
  // template literal: `\s` inside a template string is the string "s" (unknown escapes drop
  // the backslash), so the old `new RegExp(`^\s*${key}\s*=`)` could never match a line with
  // spaces around `=` - and saving a profile appended duplicate keys until ark.toml stopped
  // parsing at all.
  const idx = lines.findIndex((l, i) => {
    if (i <= start || i >= end) return false;
    const m = /^\s*([A-Za-z_][\w-]*)\s*=/.exec(l);
    return m?.[1] === key;
  });
  if (idx >= 0) {
    if (value) lines[idx] = line;
    else lines.splice(idx, 1);
  } else if (value) {
    let at = end;
    while (at > start + 1 && lines[at - 1]!.trim() === '') at--;
    lines.splice(at, 0, line);
  }
  return lines.join('\n');
}

/** Read `chat` and `chat_api_base` back from `[model]`. */
export function readModelSection(toml: string): { chat: string; apiBase: string } {
  const out = { chat: '', apiBase: '' };
  let inModel = false;
  for (const raw of toml.split(/\r?\n/)) {
    const t = raw.trim();
    if (t.startsWith('[')) { inModel = t === '[model]'; continue; }
    if (!inModel) continue;
    const m = /^(\w+)\s*=\s*"(.*)"\s*$/.exec(t);
    if (m?.[1] === 'chat') out.chat = m[2]!;
    if (m?.[1] === 'chat_api_base') out.apiBase = m[2]!;
  }
  return out;
}

/** Set `KEY=value` in .env text, keeping other lines; an empty value is left untouched. */
export function setEnvKey(env: string, key: string, value: string): string {
  if (!value) return env;
  const lines = env.split(/\r?\n/);
  const idx = lines.findIndex((l) => l.trim().startsWith(`${key}=`));
  if (idx >= 0) lines[idx] = `${key}=${value}`;
  else {
    if (lines.length && lines[lines.length - 1] === '') lines.pop();
    lines.push(`${key}=${value}`, '');
  }
  return lines.join('\n');
}

export function applyModelConfig(toml: string, env: string, p: ModelProfile): { toml: string; env: string } {
  let t = setModelKey(toml, 'chat', chatModelId(p.model));
  t = setModelKey(t, 'chat_api_base', p.apiBase.trim());
  return { toml: t, env: setEnvKey(env, keyEnvFor(p.model), p.apiKey.trim()) };
}

/** Send a one-token chat request to an OpenAI-compatible endpoint; resolves to an error message or null if OK. */
export async function testConnection(
  p: ModelProfile,
  post: (url: string, headers: Record<string, string>, body: string) => Promise<{ status: number; text: string }>,
): Promise<string | null> {
  if (!p.apiBase.trim()) return '请填写 BASE URL';
  if (!p.model.trim()) return '请填写模型';
  if (!p.apiKey.trim()) return '请填写 API Key';
  const url = `${p.apiBase.trim().replace(/\/+$/, '')}/chat/completions`;
  const body = JSON.stringify({
    model: p.model.trim().replace(/^[^/]+\//, ''),
    messages: [{ role: 'user', content: 'hi' }],
    max_tokens: 1,
  });
  try {
    const r = await post(url, { 'Content-Type': 'application/json', Authorization: `Bearer ${p.apiKey.trim()}` }, body);
    if (r.status >= 200 && r.status < 300) return null;
    return `HTTP ${r.status}: ${r.text.slice(0, 200)}`;
  } catch (e) {
    return e instanceof Error ? e.message : String(e);
  }
}
