/**
 * The rating bar under a finished assistant bubble, and the 「核查源笔记」 quick follow-up.
 *
 * Written without importing `obsidian` on purpose, like `pendingActionCard`: the bar must
 * work in jsdom exactly as it does in the real panel, and its only outputs are the callbacks
 * the host supplies. The record itself goes to `POST /v1/turns/{turn_id}/feedback`, which the
 * server files under the vault's local `.ark/turn-feedback.jsonl` — the Git worktree and the
 * long-term-memory log are not part of this interaction.
 *
 * Event wiring follows the jsdom blind-spot list: every element gets its listener when it is
 * created (never a container-level delegation on later-created children).
 */

/** The complaint classes a thumbs-down may name. Free text goes in the reason field. */
export const FEEDBACK_CATEGORIES = ['答非所问', '内容过时', '事实错误', '其他'] as const;

/** The quick follow-up the panel sends on 「核查源笔记」: re-check the sources behind the answer. */
export const VERIFY_SOURCES_PROMPT =
  '请核查你上一条回答引用的源笔记：逐条读取这些笔记，确认笔记内容是否支持回答里的结论，'
  + '指出与笔记不符的地方并给出修正。';

export interface TurnFeedbackDeps {
  /** Send the rating; resolves when the server accepted it. */
  submit(input: { rating: 'up' | 'down'; category?: string; reason?: string }): Promise<void>;
  /** Start the source-verification follow-up in this panel. */
  verifySources(): void;
}

/**
 * Render the bar into `container` and return its root.
 *
 * Thumb-up posts immediately; thumb-down opens the small form (category + reason, both
 * optional). After a successful submit the bar is replaced by a one-line thanks, and a
 * failed submit re-enables the form with an inline retry line — a Notice is the host's job.
 */
export function renderTurnFeedback(container: HTMLElement, deps: TurnFeedbackDeps): HTMLElement {
  const doc = container.ownerDocument;
  const root = doc.createElement('div');
  root.className = 'ark-turn-feedback';

  const actions = doc.createElement('div');
  actions.className = 'ark-turn-feedback-actions';

  const upButton = doc.createElement('button');
  upButton.className = 'ark-feedback-btn ark-feedback-up';
  upButton.setAttribute('type', 'button');
  upButton.setAttribute('aria-label', '有帮助');
  upButton.setAttribute('title', '有帮助');
  upButton.textContent = '👍 有帮助';

  const downButton = doc.createElement('button');
  downButton.className = 'ark-feedback-btn ark-feedback-down';
  downButton.setAttribute('type', 'button');
  downButton.setAttribute('aria-label', '有问题');
  downButton.setAttribute('title', '有问题');
  downButton.textContent = '👎 有问题';

  const verifyButton = doc.createElement('button');
  verifyButton.className = 'ark-feedback-btn ark-feedback-verify';
  verifyButton.setAttribute('type', 'button');
  verifyButton.setAttribute('aria-label', '核查源笔记');
  verifyButton.setAttribute('title', '让 Agent 复查这条回答引用的源笔记');
  verifyButton.textContent = '核查源笔记';

  actions.appendChild(upButton);
  actions.appendChild(downButton);
  actions.appendChild(verifyButton);
  root.appendChild(actions);

  const form = doc.createElement('div');
  form.className = 'ark-turn-feedback-form';
  form.hidden = true;

  const categoryLabel = doc.createElement('label');
  categoryLabel.className = 'ark-feedback-field';
  const categorySelect = doc.createElement('select');
  categorySelect.className = 'ark-feedback-category';
  categorySelect.setAttribute('aria-label', '问题分类');
  for (const category of FEEDBACK_CATEGORIES) {
    const option = doc.createElement('option');
    option.value = category;
    option.textContent = category;
    categorySelect.appendChild(option);
  }
  categoryLabel.appendChild(categorySelect);
  form.appendChild(categoryLabel);

  const reasonInput = doc.createElement('input');
  reasonInput.className = 'ark-feedback-reason';
  reasonInput.setAttribute('type', 'text');
  reasonInput.setAttribute('placeholder', '补充说明（可选）');
  reasonInput.setAttribute('aria-label', '补充说明');
  form.appendChild(reasonInput);

  const submitButton = doc.createElement('button');
  submitButton.className = 'ark-feedback-btn ark-feedback-submit';
  submitButton.setAttribute('type', 'button');
  submitButton.textContent = '提交反馈';
  form.appendChild(submitButton);

  const statusEl = doc.createElement('div');
  statusEl.className = 'ark-feedback-status';
  root.appendChild(form);
  root.appendChild(statusEl);

  let busy = false;
  let submitted = false;

  const finish = (): void => {
    submitted = true;
    form.hidden = true;
    actions.hidden = true;
    statusEl.textContent = '已收到反馈，谢谢';
    root.classList.add('ark-turn-feedback-done');
  };

  const fail = (message: string): void => {
    busy = false;
    submitButton.disabled = false;
    statusEl.textContent = message;
    root.classList.add('ark-turn-feedback-error');
  };

  const send = async (rating: 'up' | 'down'): Promise<void> => {
    if (busy || submitted) return;
    busy = true;
    submitButton.disabled = true;
    statusEl.textContent = '';
    root.classList.remove('ark-turn-feedback-error');
    const reason = reasonInput.value.trim();
    try {
      await deps.submit({
        rating,
        ...(rating === 'down' && reason ? { reason } : {}),
        ...(rating === 'down' ? { category: categorySelect.value } : {}),
      });
      finish();
    } catch (err) {
      fail(err instanceof Error ? err.message : String(err));
    }
  };

  upButton.onclick = () => void send('up');
  downButton.onclick = () => {
    if (submitted) return;
    form.hidden = !form.hidden;
  };
  verifyButton.onclick = () => deps.verifySources();
  submitButton.onclick = () => void send('down');

  container.appendChild(root);
  return root;
}
