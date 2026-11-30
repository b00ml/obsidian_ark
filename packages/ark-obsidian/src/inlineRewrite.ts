/**
 * The host side of 微伴写 (`POST /v1/creation/inline`): the one place in the plugin that turns
 * the `InlineRewriteDialog`'s ask into a real request and the answer back into what the dialog
 * renders.
 *
 * Split from `chatClient.ts` on purpose. A chat request streams SSE and belongs to a session;
 * a rewrite is a single JSON round trip that must never create one. Keeping them in separate
 * modules is what makes "an inline rewrite touches no conversation" checkable by reading one
 * file.
 *
 * Written without importing `obsidian`, like `pendingActionCard` / `turnFeedback` / `tiers`, so
 * it runs in jsdom exactly as it does in the panel.
 */

import { INLINE_REWRITE_ACTIONS, type InlineRewriteAction } from '../../ark-ui/src/index';

/** The four asks, re-exported so the gate can compare the frontend vocabulary to the snapshot. */
export { INLINE_REWRITE_ACTIONS, type InlineRewriteAction };

export interface InlineRewriteAsk {
  action: InlineRewriteAction;
  /** The selected passage — the only text being rewritten. */
  text: string;
  /** Present only for `custom`. */
  instruction?: string;
  contextBefore?: string;
  contextAfter?: string;
  notePath?: string;
  /** Aborts the request when the writer cancels or re-asks. */
  signal: AbortSignal;
}

export interface InlineRewriteUsageWire {
  prompt: number;
  completion: number;
  total: number;
}

/** One suggestion as the dialog consumes it. */
export interface InlineRewriteResult {
  rewritten: string;
  /** The model that actually answered. */
  model: string;
  /** The tier that could not serve, when the fast tier fell back to the conversation model. */
  fallbackFrom: string | null;
  usage: InlineRewriteUsageWire | null;
}

/** The model tiers the rewrite's fallback can name; anything else is dropped, not surfaced. */
const FALLBACK_TIERS: readonly string[] = ['auto', 'fast', 'chat', 'deep'];

/**
 * One response body as the dialog's result, or a thrown error.
 *
 * The body is validated rather than trusted: a suggestion is about to replace the writer's
 * prose, so a 200 whose text is missing or blank is a failure, never an empty preview.
 */
export function parseInlineRewrite(raw: unknown): InlineRewriteResult {
  if (raw === null || typeof raw !== 'object') {
    throw new Error('改写接口返回了非预期的响应');
  }
  const body = raw as Record<string, unknown>;
  const rewritten = typeof body.rewritten === 'string' ? body.rewritten : '';
  if (rewritten.trim() === '') {
    throw new Error('改写接口没有返回可用的改写结果');
  }
  if (typeof body.model !== 'string' || body.model === '') {
    throw new Error('改写接口没有说明是哪个模型改写的');
  }
  const fallback = typeof body.fallback_from === 'string' ? body.fallback_from : null;
  const usageRaw = body.usage;
  const usage =
    usageRaw !== null && typeof usageRaw === 'object'
      ? {
          prompt: numberOrZero((usageRaw as Record<string, unknown>).prompt),
          completion: numberOrZero((usageRaw as Record<string, unknown>).completion),
          total: numberOrZero((usageRaw as Record<string, unknown>).total),
        }
      : null;
  return {
    rewritten,
    model: body.model,
    fallbackFrom: fallback !== null && FALLBACK_TIERS.includes(fallback) ? fallback : null,
    usage,
  };
}

function numberOrZero(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}

/** What to tell the writer when the route refused; the raw body is a diagnostic, not a message. */
export function inlineRewriteFailureMessage(status: number, body: string): string {
  const lowered = body.toLowerCase();
  if (status === 429) {
    if (lowered.includes('daily')) return '今日的模型用量已用完：明天再试，或在 ark.toml 里放开 [budget.agent] daily_tokens';
    if (lowered.includes('session')) return '本轮的模型用量已用完：在 ark.toml 里放开 [budget.agent] session_tokens，或重启 ark serve';
    return '预算已用完：检查 ark.toml 里的 [budget.agent]';
  }
  if (status === 422 && lowered.includes('instruction')) {
    return '自定义改写需要先写一句指令';
  }
  if (status === 422) {
    return '这段文字不能改写：换一段再试';
  }
  if (status === 503) {
    return '没有可用的模型：在 ark.toml 的 [model] 里填 chat，然后重启 ark serve';
  }
  if (status === 502) {
    // The server already speaks to the writer here (it names the model failure), so pass it on
    // rather than replacing a specific sentence with a generic one.
    const detail = jsonDetail(body);
    return detail !== '' ? detail : '改写失败：模型没有返回可用的结果，请重试';
  }
  if (status === 401) {
    return 'token 被拒绝：核对设置里的 token 与 vault 的 .env 里的 ARK_TOKEN';
  }
  return `${status}: ${body}`;
}

/** The `detail` string out of a FastAPI error body, or ''. */
function jsonDetail(body: string): string {
  try {
    const parsed = JSON.parse(body) as { detail?: unknown };
    return typeof parsed.detail === 'string' ? parsed.detail : '';
  } catch {
    return '';
  }
}

/**
 * Ask for one rewrite and return the suggestion.
 *
 * A blank custom instruction is refused here as well as on the server: sending it would spend
 * a round trip to learn what this module already knows, and the dialog shows the same sentence.
 */
export async function requestInlineRewrite(
  baseUrl: string,
  token: string,
  ask: InlineRewriteAsk,
): Promise<InlineRewriteResult> {
  if (ask.action === 'custom') {
    const instruction = (ask.instruction ?? '').trim();
    if (instruction === '') {
      throw new Error('自定义改写需要先写一句指令');
    }
  }

  // Only fields with something to say travel: an absent context must not shape the prompt.
  const payload: Record<string, unknown> = { text: ask.text, action: ask.action };
  if (ask.action === 'custom') payload.instruction = (ask.instruction ?? '').trim();
  if (ask.contextBefore) payload.context_before = ask.contextBefore;
  if (ask.contextAfter) payload.context_after = ask.contextAfter;
  if (ask.notePath) payload.note_path = ask.notePath;

  const url = `${baseUrl.trim().replace(/\/+$/, '')}/v1/creation/inline`;
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify(payload),
    signal: ask.signal,
  });
  if (!res.ok) {
    throw new Error(inlineRewriteFailureMessage(res.status, await res.text()));
  }
  return parseInlineRewrite(await res.json());
}
