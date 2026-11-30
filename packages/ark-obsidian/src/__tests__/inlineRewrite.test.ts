import { createServer, type Server } from 'node:http';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  INLINE_REWRITE_ACTIONS,
  inlineRewriteFailureMessage,
  parseInlineRewrite,
  requestInlineRewrite,
  type InlineRewriteAsk,
} from '../inlineRewrite';

/**
 * The host side of 微伴写: the one place that turns the dialog's ask into a real
 * `POST /v1/creation/inline` and the response back into what the dialog renders.
 *
 * Everything here is observed the way the real host observes it — a JSON body on a socket,
 * a response body off it — so the wire shape stays pinned to the committed contract instead
 * of to an internal helper's idea of it. The response fixtures below carry every field the
 * frontend reads, deliberately (docs/testing.md: a fixture missing a field hides a cross-layer
 * mismatch).
 */

let server: Server;
let baseUrl: string;
let captured: { body: Record<string, unknown> | null; authorization: string | undefined };
let respond: (req: { body: Record<string, unknown> }) => { status: number; body: unknown };

beforeEach(async () => {
  captured = { body: null, authorization: undefined };
  respond = () => ({
    status: 200,
    body: { rewritten: '改写后的文字', model: 'openai/fast', fallback_from: null, usage: { prompt: 30, completion: 8, total: 38 } },
  });
  server = createServer((req, res) => {
    const chunks: Buffer[] = [];
    req.on('data', (chunk) => chunks.push(chunk as Buffer));
    req.on('end', () => {
      const raw = Buffer.concat(chunks).toString('utf8');
      captured.body = raw === '' ? null : (JSON.parse(raw) as Record<string, unknown>);
      captured.authorization = req.headers.authorization;
      const { status, body } = respond({ body: captured.body ?? {} });
      res.writeHead(status, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(body));
    });
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  baseUrl = `http://127.0.0.1:${typeof address === 'object' && address !== null ? address.port : 0}`;
});

afterEach(async () => {
  await new Promise<void>((resolve) => server.close(() => resolve()));
});

/** One ask, as the dialog builds it (mirrors `InlineRewriteAsk`). */
function ask(overrides: Partial<InlineRewriteAsk> = {}): InlineRewriteAsk {
  return {
    action: 'polish',
    text: '原文这一段。',
    signal: new AbortController().signal,
    ...overrides,
  };
}

describe('requestInlineRewrite · the request body', () => {
  it('posts the passage, the action and the custom instruction the dialog asked for', async () => {
    await requestInlineRewrite(baseUrl, 'tok-1', ask({ action: 'custom', instruction: '改成清单体' }));

    expect(captured.body).toMatchObject({
      text: '原文这一段。',
      action: 'custom',
      instruction: '改成清单体',
    });
    expect(captured.authorization).toBe('Bearer tok-1');
  });

  it('carries the context and note path when the host supplies them, and omits them otherwise', async () => {
    await requestInlineRewrite(
      baseUrl,
      'tok-1',
      ask({ contextBefore: '上文', contextAfter: '下文', notePath: '笔记/草稿.md' }),
    );
    expect(captured.body).toMatchObject({
      context_before: '上文',
      context_after: '下文',
      note_path: '笔记/草稿.md',
    });

    await requestInlineRewrite(baseUrl, 'tok-1', ask({ action: 'concise' }));
    // An absent field is absent on the wire, not `undefined`/null: the request stays the shape
    // every other preset sends.
    expect(Object.keys(captured.body ?? {}).sort()).toEqual(['action', 'text']);
  });

  it('never sends an empty custom instruction (the server refuses it anyway)', async () => {
    await expect(requestInlineRewrite(baseUrl, 'tok-1', ask({ action: 'custom', instruction: '   ' })))
      .rejects.toThrow(/指令/);
    expect(captured.body).toBeNull();
  });

  it('sends the abort signal through, so cancelling really cancels the request', async () => {
    const controller = new AbortController();
    controller.abort();

    await expect(
      requestInlineRewrite(baseUrl, 'tok-1', ask({ signal: controller.signal })),
    ).rejects.toThrow();
    expect(captured.body).toBeNull();
  });
});

describe('requestInlineRewrite · the response', () => {
  it('returns the rewritten text, the serving model and the usage', async () => {
    respond = () => ({
      status: 200,
      body: {
        rewritten: '改写后的文字',
        model: 'openai/fast',
        fallback_from: null,
        usage: { prompt: 30, completion: 8, total: 38 },
      },
    });

    const result = await requestInlineRewrite(baseUrl, 'tok-1', ask());

    expect(result.rewritten).toBe('改写后的文字');
    expect(result.model).toBe('openai/fast');
    expect(result.fallbackFrom).toBeNull();
    expect(result.usage).toEqual({ prompt: 30, completion: 8, total: 38 });
  });

  it('turns an exhausted budget into a sentence the writer can act on', async () => {
    respond = () => ({
      status: 429,
      body: { detail: 'Daily token limit reached (25/10)' },
    });

    await expect(requestInlineRewrite(baseUrl, 'tok-1', ask())).rejects.toThrow(/daily_tokens/);
  });

  it('turns a refused custom ask into the sentence that says what to type', async () => {
    respond = () => ({
      status: 422,
      body: { detail: [{ msg: "Value error, action 'custom' requires a non-empty instruction" }] },
    });

    await expect(requestInlineRewrite(baseUrl, 'tok-1', ask({ action: 'custom', instruction: 'x' })))
      .rejects.toThrow(/指令/);
  });

  it('reports a failed model call instead of pretending it succeeded', async () => {
    respond = () => ({ status: 502, body: { detail: '模型没有返回可用的改写结果，请重试。' } });

    await expect(requestInlineRewrite(baseUrl, 'tok-1', ask())).rejects.toThrow(/改写结果/);
  });

  it('rejects a 200 whose body has no suggestion, rather than showing an empty preview', async () => {
    respond = () => ({ status: 200, body: { model: 'openai/fast' } });

    await expect(requestInlineRewrite(baseUrl, 'tok-1', ask())).rejects.toThrow();
  });
});

describe('parseInlineRewrite · the contract vocabulary', () => {
  it('keeps the four action names the contract pins', () => {
    // The dialog and the server must agree on these literals; contractGate.test.ts checks the
    // snapshot side against `INLINE_REWRITE_ACTIONS`.
    expect([...INLINE_REWRITE_ACTIONS]).toEqual(['concise', 'polish', 'expand', 'custom']);
  });

  it('accepts the documented shape and drops an unknown fallback tier', () => {
    const parsed = parseInlineRewrite({
      rewritten: 'x',
      model: 'openai/fast',
      fallback_from: 'fast',
      usage: { prompt: 1, completion: 2, total: 3 },
    });
    expect(parsed).toEqual({
      rewritten: 'x',
      model: 'openai/fast',
      fallbackFrom: 'fast',
      usage: { prompt: 1, completion: 2, total: 3 },
    });

    expect(parseInlineRewrite({ rewritten: 'x', model: 'm', fallback_from: 'nonsense' }).fallbackFrom).toBeNull();
    expect(parseInlineRewrite({ rewritten: 'x', model: 'm' }).usage).toBeNull();
  });

  it('refuses a body that is not the contract shape', () => {
    expect(() => parseInlineRewrite(null)).toThrow();
    expect(() => parseInlineRewrite({ rewritten: '   ', model: 'm' })).toThrow();
    expect(() => parseInlineRewrite({ rewritten: 'x' })).toThrow();
  });
});

describe('inlineRewriteFailureMessage', () => {
  it('names the fix for every refusal the route can answer with', () => {
    expect(inlineRewriteFailureMessage(429, 'Daily token limit reached (1/1)')).toMatch(/daily_tokens/);
    expect(inlineRewriteFailureMessage(429, 'Session token limit reached (1/1)')).toMatch(/session_tokens/);
    expect(inlineRewriteFailureMessage(422, 'action custom requires a non-empty instruction')).toMatch(/指令/);
    expect(inlineRewriteFailureMessage(503, 'No model configured')).toMatch(/模型/);
    expect(inlineRewriteFailureMessage(401, 'Unauthorized')).toMatch(/token/i);
    // Anything unrecognised still carries the status, so a bug report can quote it.
    expect(inlineRewriteFailureMessage(500, 'boom')).toBe('500: boom');
  });
});
