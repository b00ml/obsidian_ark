/**
 * `查看双栏 Diff`: one revision snapshot's own diff, in the shared `SplitDiffView`.
 *
 * A `Modal` because the comparison needs the width of the window, not of the Ark sidebar — side by
 * side two columns of prose in a 300px panel is a diff nobody can read. Everything visual comes
 * from `packages/ark-ui` (DESIGN.md §5): this file owns the modal shell and the fetch, never the
 * rendering.
 *
 * No `obsidian` import beyond the shell class, so the row-parsing half stays testable — the fetch
 * itself is injected as `load`, which is also what lets a test drive it without a server.
 */

import { Modal, Notice, type App } from 'obsidian';
import { mountSplitDiffView, parseUnifiedDiff, type DiffFile } from '../../ark-ui/src/index';
import { parseHistory } from './historyLineParser';
import { diffOfCommit } from './reviseTurn';

/**
 * The snapshot's diff from a `history(diff=True)` receipt, or null when it is not in the window.
 *
 * The receipt is parsed with the same reader the 历史 tab uses, so a commit's row means the same
 * thing in both places.
 */
export function turnDiffFromHistory(text: string, commit: string): string | null {
  return diffOfCommit(parseHistory(text), commit);
}

/**
 * The diff, or an empty list when the snapshot touched no text the diff model can show.
 *
 * `mountSplitDiffView` takes either unified text or structured files; a revision always produces
 * unified text (git wrote it), so the structured branch here is only the guard for "there was
 * nothing to show".
 */
export function turnDiffInput(diff: string | null): { diff: string } | { files: DiffFile[] } | null {
  if (diff === null) return null;
  const files = parseUnifiedDiff(diff);
  return files.length > 0 ? { diff } : null;
}

/** Open one snapshot's diff, fetching it through the caller's `history` tool. */
export class TurnDiffModal extends Modal {
  constructor(
    app: App,
    private readonly commit: string,
    private readonly load: () => Promise<string>,
  ) {
    super(app);
  }

  onOpen(): void {
    const { contentEl, modalEl, titleEl } = this;
    modalEl?.addClass?.('ark-turn-diff-modal');
    titleEl.setText(`本轮改动 ${this.commit.slice(0, 8)}`);
    const mount = contentEl.createDiv({ cls: 'ark-turn-diff' });
    const unmount = mountSplitDiffView(mount, { loading: true });
    void this.load()
      .then((text) => {
        const diff = turnDiffFromHistory(text, this.commit);
        const input = turnDiffInput(diff);
        unmount();
        if (input === null) {
          // Not an error: the commit may be older than the history window, or the turn's snapshot
          // may have been reverted already. Saying which is better than an empty box.
          mountSplitDiffView(mount, { error: `在历史里找不到 ${this.commit.slice(0, 8)} 的改动。` });
          return;
        }
        mountSplitDiffView(mount, input);
      })
      .catch((error: unknown) => {
        unmount();
        const message = error instanceof Error ? error.message : String(error);
        mountSplitDiffView(mount, { error: message });
        new Notice(`读取本轮改动失败：${message}`);
      });
  }

  onClose(): void {
    this.contentEl.empty();
  }
}
