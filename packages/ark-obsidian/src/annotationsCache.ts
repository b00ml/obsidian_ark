/**
 * The open-remark tallies the shell has learned, kept in one place.
 *
 * Two surfaces need the same number and must never disagree: the `批注` tab's badge, and
 * `ark.workbench.active_note.open_annotations_count` on the next chat request. So the number is
 * read from one object owned by the plugin — the tab writes what `/v1/annotations` answered, the
 * selection surface bumps it when it stores a remark, and the chat request reads it.
 *
 * Deliberately not persisted: this is a live view of the vault's annotation files, and a saved
 * tally would survive a restart as a number about a note somebody has since edited. A miss reads
 * as 0, which is what the badge shows for a note nobody has reviewed yet.
 *
 * It is *also* keyed by note path rather than being "the current count", so switching notes
 * cannot carry the previous note's number into the next request: the lookup for the new path
 * simply finds nothing.
 */

import type { AnnotationListPayload } from './annotationsClient';

export class AnnotationOpenCounts {
  private counts: Record<string, number> = {};

  /**
   * Take the tallies one `GET /v1/annotations` answer covers.
   *
   * A vault-wide answer (`note_path === null`, the `全部笔记` filter) replaces everything; a
   * single-note answer refreshes that note alone, so a `当前页` refresh cannot blank the rest of
   * the tallies it never asked about.
   */
  absorb(payload: AnnotationListPayload): void {
    if (payload.note_path === null) {
      this.counts = { ...payload.open_counts };
      return;
    }
    const scoped = payload.note_path;
    const count = payload.open_counts[scoped] ?? 0;
    const next = { ...this.counts };
    // Zero is deleted rather than stored: an entry with nothing in it is indistinguishable
    // from a stale one, and the lookup already answers 0 for both.
    if (count > 0) next[scoped] = count;
    else delete next[scoped];
    this.counts = next;
  }

  /** One more open remark on `path`: a write landed and the panel has not reloaded yet. */
  increment(path: string): void {
    this.counts[path] = (this.counts[path] ?? 0) + 1;
  }

  /** How many remarks wait on `path`; 0 for an unknown path and for "no note open". */
  countFor(path: string | null): number {
    if (path === null) return 0;
    return this.counts[path] ?? 0;
  }

  /** Forget every tally (no note is open, or the vault changed under the panel). */
  forget(): void {
    this.counts = {};
  }

  /** A copy, for callers that paint from it (never the live map). */
  snapshot(): Record<string, number> {
    return { ...this.counts };
  }
}
