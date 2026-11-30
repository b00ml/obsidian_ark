/**
 * `InlineRewriteDialog` — 微伴写: one selected passage, one suggestion, two ways to keep it.
 *
 * Host-agnostic like every ark-ui primitive: it never calls a server. `request` is the
 * host's model call (Obsidian's adapter passes `POST /v1/creation/inline`), so the dialog
 * carries no credentials, no base URL and no `fetch` — which is also what keeps the whole
 * cancel story testable without a network.
 *
 * The three contracts the ticket pins:
 *  - the three presets plus a one-line custom instruction, each producing its own ask;
 *  - cancelling while a request is in flight aborts it (`AbortSignal`) and fires no apply
 *    callback at all — a cancel can never edit the writer's note;
 *  - the suggestion is previewed through the shared `SplitDiffView`, so the word-level
 *    comparison is the same one the history panel and the revise flow use.
 *
 * A late response is dropped rather than shown: every ask bumps a generation, and only the
 * newest generation may land (`createGenerationGuard`), so switching presets mid-flight
 * cannot show the answer to the question the writer stopped asking.
 */

import { useEffect, useRef, useState } from 'preact/hooks';
import { SplitDiffView } from '../splitDiff/SplitDiffView';
import { createGenerationGuard, type GenerationGuard } from '../splitDiff/generationGuard';

/** The four asks the dialog can send, in the order the preset buttons render. */
export const INLINE_REWRITE_ACTIONS = ['concise', 'polish', 'expand', 'custom'] as const;
export type InlineRewriteAction = (typeof INLINE_REWRITE_ACTIONS)[number];

/** The three presets, in the order the buttons render (the fourth is the custom input). */
const PRESETS: { action: InlineRewriteAction; label: string }[] = [
  { action: 'concise', label: '精简' },
  { action: 'polish', label: '润色' },
  { action: 'expand', label: '扩写' },
];

export const INLINE_REWRITE_TITLE = '快捷润色';
export const INLINE_REWRITE_APPLY_LABEL = '替换原文';
export const INLINE_REWRITE_INSERT_LABEL = '在下方插入';
export const INLINE_REWRITE_CANCEL_LABEL = '取消';
export const INLINE_REWRITE_CUSTOM_PLACEHOLDER = '或写一句自定义指令，然后点生成改写';
/** The confirm button: nothing is requested until the writer presses it. */
export const INLINE_REWRITE_GENERATE_LABEL = '生成改写';
export const INLINE_REWRITE_GENERATING_LABEL = '正在改写…';

/** One ask, exactly as the host turns it into a `/v1/creation/inline` body. */
export interface InlineRewriteAsk {
  action: InlineRewriteAction;
  text: string;
  /** Present only for `custom`. */
  instruction?: string;
  contextBefore?: string;
  contextAfter?: string;
  notePath?: string;
  /** Aborts the host's in-flight request when the writer cancels or re-asks. */
  signal: AbortSignal;
}

/** What one suggestion is: the text to apply and who produced it. */
export interface InlineRewriteResult {
  rewritten: string;
  /** The model that actually served it, shown so a fallback is visible, not guessed. */
  model?: string;
}

export interface InlineRewriteDialogProps {
  /** The passage being rewritten — the only text that can be replaced. */
  text: string;
  /** The host's model call. Rejects (or aborts) to report a failure. */
  request: (ask: InlineRewriteAsk) => Promise<InlineRewriteResult>;
  /** 替换原文: replace the selection in place. */
  onReplace: (rewritten: string) => void;
  /** 在下方插入: keep the original and add the suggestion below it. */
  onInsertBelow: (rewritten: string) => void;
  /** Dismissed without applying anything (also fired by `Esc`). */
  onCancel: () => void;
  /** Which ask is selected when the dialog opens; the first suggestion uses it immediately. */
  initialAction?: InlineRewriteAction;
  /** Reference text the host wants sent with every ask (a paragraph either side). */
  contextBefore?: string;
  contextAfter?: string;
  notePath?: string;
}

export function InlineRewriteDialog({
  text,
  request,
  onReplace,
  onInsertBelow,
  onCancel,
  initialAction = 'polish',
  contextBefore,
  contextAfter,
  notePath,
}: InlineRewriteDialogProps) {
  const [action, setAction] = useState<InlineRewriteAction>(initialAction);
  const [instruction, setInstruction] = useState('');
  const [result, setResult] = useState<InlineRewriteResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Opening the dialog asks for nothing: the writer picks a way (or types an instruction) and
  // presses the confirm button. An auto-request on mount spent a model call before the writer
  // had said what they wanted, and a preset click then re-ran it — two answers for one intent.
  const [busy, setBusy] = useState(false);

  // One abort controller per in-flight ask, plus the generation guard that drops a stale
  // answer. Both live in refs: they are identity, not rendered state.
  const abortRef = useRef<AbortController | null>(null);
  const guardRef = useRef<GenerationGuard | null>(null);
  if (!guardRef.current) guardRef.current = createGenerationGuard();
  // `onCancel` and the dismissal are read from refs so the one-time Esc listener never
  // captures a stale closure.
  const cancelRef = useRef(onCancel);
  cancelRef.current = onCancel;
  const dismissRef = useRef<() => void>(() => {});
  // The chosen preset lives in a ref as well as state: a click on 生成改写 can land in the same
  // tick as the preset click, and `submit` must read the choice the writer just made rather than
  // last render's value.
  const actionRef = useRef<InlineRewriteAction>(initialAction);

  const submit = (nextAction: InlineRewriteAction, custom: string): void => {
    const trimmed = custom.trim();
    // A custom ask with nothing typed sends nothing: there is no instruction to follow, and
    // the server would refuse it anyway (contract). Stay put and let the writer type.
    if (nextAction === 'custom' && trimmed === '') {
      setAction('custom');
      actionRef.current = 'custom';
      setError(null);
      setBusy(false);
      return;
    }
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setAction(nextAction);
    actionRef.current = nextAction;
    setBusy(true);
    setError(null);

    const ask: InlineRewriteAsk = {
      action: nextAction,
      text,
      ...(nextAction === 'custom' ? { instruction: trimmed } : {}),
      ...(contextBefore ? { contextBefore } : {}),
      ...(contextAfter ? { contextAfter } : {}),
      ...(notePath ? { notePath } : {}),
      signal: controller.signal,
    };

    void guardRef.current!.run(() => request(ask)).then(
      (settled) => {
        if (settled === null) return; // a newer ask superseded this one: stay silent
        setResult(settled);
        setBusy(false);
      },
      (cause: unknown) => {
        // A cancel is not a failure: the writer asked for nothing to happen.
        if (controller.signal.aborted) return;
        setError(cause instanceof Error ? cause.message : String(cause));
        setBusy(false);
      },
    );
  };

  // Unmounting aborts an in-flight ask: a host that tears the dialog down (a note switch, a tab
  // change) must not have a late answer applied to whatever it renders next. No ask is started
  // here — the writer chooses the way and presses 生成改写.
  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      guardRef.current?.next();
    };
    // One lifecycle per opening: the props are the dialog's opening state, not live inputs.
  }, []);

  // Esc closes and aborts: the writer's note is never touched by a dismissal.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key !== 'Escape') return;
      dismissRef.current();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, []);

  const dismiss = (): void => {
    // Aborting stops the request; bumping the generation is what makes the answer *unusable*
    // if it lands anyway (a transport that ignores its signal still cannot edit a note the
    // writer walked away from).
    abortRef.current?.abort();
    guardRef.current!.next();
    setResult(null);
    setBusy(false);
    cancelRef.current();
  };
  dismissRef.current = dismiss;

  const apply = (apply: (rewritten: string) => void) => (): void => {
    if (result === null) return;
    apply(result.rewritten);
  };

  const changed = result !== null && result.rewritten.trim() !== text.trim();

  return (
    <div class="ark-inline-rewrite" role="dialog" aria-modal="true" aria-label={INLINE_REWRITE_TITLE}>
      <div class="ark-inline-rewrite-head">
        <span class="ark-inline-rewrite-title">{INLINE_REWRITE_TITLE}</span>
        {result?.model && <span class="ark-inline-rewrite-model">{result.model}</span>}
      </div>

      <div class="ark-inline-rewrite-presets" role="group" aria-label="改写方式">
        {PRESETS.map((preset) => (
          <button
            key={preset.action}
            type="button"
            class="ark-inline-rewrite-preset"
            aria-pressed={preset.action === action}
            onClick={() => {
              // Selecting a preset only marks the choice: the request waits for 生成改写 (or
              // Enter in the instruction box), so switching between presets costs nothing.
              setAction(preset.action);
              actionRef.current = preset.action;
              setError(null);
            }}
          >
            {preset.label}
          </button>
        ))}
      </div>

      <input
        type="text"
        class="ark-inline-rewrite-instruction"
        value={instruction}
        placeholder={INLINE_REWRITE_CUSTOM_PLACEHOLDER}
        aria-label="自定义改写指令"
        onInput={(event) => setInstruction((event.target as HTMLInputElement).value)}
        onKeyDown={(event) => {
          if (event.key !== 'Enter') return;
          event.preventDefault();
          // Read the DOM value, not the last rendered state: Enter can land in the same tick as
          // the final keystroke of the instruction, before state has flushed.
          const typed = (event.target as HTMLInputElement).value.trim();
          if (typed === '') {
            // Nothing typed is not a custom ask. Run the chosen preset instead — and if the
            // choice is `custom` itself, there is nothing to send at all.
            if (actionRef.current === 'custom') return;
            submit(actionRef.current, '');
            return;
          }
          submit('custom', typed);
        }}
      />

      {/* One confirm for both ways of asking: a preset still needs a press, and a typed
          instruction uses the same button, so there is exactly one place a request starts.
          The label stays 生成改写 while busy (only its disabled state changes) so the button is
          always findable by the same words — a label that swaps to 正在改写 made the control
          vanish from anything looking it up by name. */}
      <div class="ark-inline-rewrite-ask">
        <button
          type="button"
          class="ark-inline-rewrite-generate"
          disabled={busy || (action === 'custom' && instruction.trim() === '')}
          onClick={() => {
            const typed = instruction.trim();
            // A typed instruction wins over the selected preset: it is the more specific ask.
            // With nothing typed the current preset is the ask, and `custom` is only reachable
            // when the writer actually selected it.
            const next: InlineRewriteAction = typed === '' ? actionRef.current : 'custom';
            submit(next, typed);
          }}
        >
          {INLINE_REWRITE_GENERATE_LABEL}
        </button>
      </div>

      {error !== null ? (
        <div class="ark-inline-rewrite-error" role="alert">
          {error}
        </div>
      ) : busy ? (
        <div class="ark-inline-rewrite-state">正在改写…</div>
      ) : result === null ? (
        <div class="ark-inline-rewrite-state">选一种改写方式，或写一句指令，然后点「生成改写」</div>
      ) : (
        <SplitDiffView files={[{ path: '', before: text, after: result.rewritten }]} />
      )}

      <div class="ark-inline-rewrite-foot">
        <button type="button" class="ark-inline-rewrite-cancel" onClick={() => dismiss()}>
          {INLINE_REWRITE_CANCEL_LABEL}
        </button>
        <button
          type="button"
          class="ark-inline-rewrite-insert"
          disabled={!changed}
          onClick={apply(onInsertBelow)}
        >
          {INLINE_REWRITE_INSERT_LABEL}
        </button>
        {/* The primary action; the host restates its emphasis as `button.ark-inline-rewrite-apply`
            because Obsidian's own button rule out-specifies a bare class (DESIGN.md §4). */}
        <button
          type="button"
          class="mod-cta ark-inline-rewrite-apply"
          disabled={!changed}
          onClick={apply(onReplace)}
        >
          {INLINE_REWRITE_APPLY_LABEL}
        </button>
      </div>
    </div>
  );
}
