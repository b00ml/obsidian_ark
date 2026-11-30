/**
 * What a revision turn leaves behind on the bubble: the two actions the user needs after reading
 * the Agent's work, keyed by the snapshot the turn committed.
 *
 * Kept out of `chatView.ts` (which imports `obsidian`) because it is the part worth testing: which
 * turns get the bar, and what the bar is allowed to claim. One rule matters above all — a turn that
 * committed nothing has nothing to diff and nothing to undo, so it gets no bar at all rather than
 * two dead buttons.
 */

/** The minimum a turn must report for the bubble bar to exist. */
export interface ReviseTurnFacts {
  /** The snapshot the turn committed, or null when it wrote nothing. */
  commit: string | null;
  /** How many files that snapshot touched. */
  files: number;
}

/** What the bar under a revision turn offers, or null when the turn does not earn one. */
export interface ReviseBubbleActions {
  commit: string;
  files: number;
  /** `查看双栏 Diff`: the snapshot's own diff, through the shared SplitDiffView. */
  diffLabel: string;
  /** `撤销本轮`: one revert that restores the note *and* reopens the remarks it settled. */
  undoLabel: string;
}

export const REVISE_DIFF_LABEL = '查看双栏 Diff';
export const REVISE_UNDO_LABEL = '撤销本轮';

/**
 * The actions one finished turn earns, or null.
 *
 * `files === 0` is treated as "nothing happened" even when a commit was reported: the server sends
 * `files: 0` for a turn whose writes were all reverted or whose operation was empty, and offering
 * an undo for it would revert somebody else's commit.
 */
export function reviseBubbleActions(facts: ReviseTurnFacts | null | undefined): ReviseBubbleActions | null {
  if (facts === null || facts === undefined) return null;
  const { commit, files } = facts;
  if (typeof commit !== 'string' || commit.trim() === '') return null;
  if (!Number.isInteger(files) || files <= 0) return null;
  return { commit, files, diffLabel: REVISE_DIFF_LABEL, undoLabel: REVISE_UNDO_LABEL };
}

/**
 * Whether a finished turn should refresh the `批注` tab and the editor underlines.
 *
 * Two independent reasons, and both are real: a turn that committed a snapshot may have resolved
 * remarks (the panel's list and the underlines are now stale), and a turn that committed nothing
 * may still have been a revision that decided every remark was fine as it was.
 *
 * A turn with neither a snapshot nor a revise request changed no annotation, so it must not cause
 * a refetch: the panel would flicker on every ordinary question.
 */
export function shouldRefreshAnnotations(input: {
  committed: boolean;
  revision: boolean;
}): boolean {
  return input.committed || input.revision;
}

/**
 * One commit's diff out of a `history(diff=True)` receipt, or null when the commit is not there.
 *
 * Core's `history` has no per-commit lookup — it lists the newest `limit` Ark commits with their
 * diffs — so the turn's own snapshot is found by prefix among the rows it returned. A null answer
 * is honest: the commit may be older than the window, or pruned out of the vault's history.
 */
export function diffOfCommit(
  entries: readonly { sha: string; diff?: string }[],
  commit: string,
): string | null {
  const wanted = commit.trim().toLowerCase();
  if (wanted === '') return null;
  for (const entry of entries) {
    const sha = entry.sha.toLowerCase();
    // Rows carry the 8-character prefix; `ark.snapshot` carries the full id.
    if (sha !== '' && (wanted === sha || wanted.startsWith(sha))) {
      return entry.diff ?? null;
    }
  }
  return null;
}
