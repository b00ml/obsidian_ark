/**
 * Turning an `ark.error` code into something a person can act on.
 *
 * The panel used to print the server's code (`budget`) above the server's sentence, which told the
 * user nothing about what to do next. The code is still kept — it goes in a `data-code` attribute
 * and a tooltip, where it helps when someone reports a bug — but what is shown is a title, the
 * server's message, and the one action that actually changes the outcome.
 *
 * `hint` carries advice only: the raw message is rendered separately, so repeating it here would
 * print the same sentence twice.
 */

export type ErrorAction = 'settings' | 'new-conversation' | 'retry';

export interface ErrorPresentation {
  /** What happened, in the user's terms. */
  title: string;
  /** What to do about it. */
  hint: string;
  /** The single button worth offering, or null when there is nothing to click. */
  action: ErrorAction | null;
}

export const ACTION_LABELS: Record<ErrorAction, string> = {
  settings: '打开设置',
  'new-conversation': '新建对话',
  retry: '重试',
};

const BUDGET_HINT =
  '额度按每次模型调用累加，含工具往返，所以一轮长对话会很快用完。可以新建对话（计数按会话清零），或在 ark.toml 的 [budget.agent] 里调大 session_tokens。';

const CONFIG_HINT = '检查 ark.toml 的 [model] 段是否配了 chat，改完重启 ark serve。';

const MODEL_HINT =
  '稍后重试；如果一直失败，检查 ark.toml 里的 chat_api_base 和 vault 的 .env 里的 key。';

const DEFAULT_HINT = '可以重试；如果反复出现，把这条错误连同 Ark 的 serve 日志一起留着。';

const INDETERMINATE_HINT =
  '这次调用可能已经生效，也可能没有，所以没有自动重发。先到目标系统核实实际结果，再决定要不要重新发起。';

/** Presentation for an agent error. Unknown codes fall back to the message as the title. */
export function describeError(code: string, message: string): ErrorPresentation {
  const detail = message.trim();

  switch (code) {
    case 'budget':
      return { title: '这一轮的额度用完了', hint: BUDGET_HINT, action: 'new-conversation' };
    case 'configuration':
      return { title: '服务器还没配好对话模型', hint: CONFIG_HINT, action: 'settings' };
    case 'model':
      return { title: '模型调用失败', hint: MODEL_HINT, action: 'retry' };
    case 'tool_indeterminate':
      // An outside write whose result is unknown: retrying is the one thing that must not be
      // one click away, because nobody knows yet whether the first call took effect.
      return { title: '这次工具调用的结果未知', hint: INDETERMINATE_HINT, action: null };
    default:
      return {
        title: detail === '' ? '运行出错' : detail,
        hint: DEFAULT_HINT,
        action: 'retry',
      };
  }
}
