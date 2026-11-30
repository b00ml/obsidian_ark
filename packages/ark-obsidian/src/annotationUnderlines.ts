/**
 * Which open annotations deserve an inline underline, and the one store the editor reads them from.
 *
 * Two facts decide whether a remark can be painted under text: the note is still the one the
 * remark belongs to, and the range the server relocated it to actually exists in the document
 * being edited. A drifted remark has no honest place to point at, so it gets no line at all —
 * an underline on the wrong paragraph is worse than no underline. This module owns that decision
 * and nothing else: no Obsidian import, no CodeMirror import, so the rules are unit-testable
 * without either host.
 *
 * The store is the seam between the two halves: the shell (which can reach `/v1/annotations`)
 * writes, and every registered editor extension reads and repaints. `subscribe` returns the
 * detach function the extension's `destroy()` calls, which is what keeps a closed editor from
 * leaving a listener behind.
 */

/** The base class every underline wears, so CSS and click handling have one stable hook. */
export const UNDERLINE_CLASS = 'ark-ann-underline';

/** Intent classes are `ark-ann-tag-<tag>`: one low-saturation underline colour per tag. */
export const UNDERLINE_TAG_PREFIX = 'ark-ann-tag-';

/** The five intents the contract fixes, in the order the panel lists them. */
export const UNDERLINE_TAGS = ['delete', 'rewrite', 'expand', 'verify', 'idea'] as const;
export type UnderlineTag = (typeof UNDERLINE_TAGS)[number];

/** The tag's own class; an unknown tag is styled as `idea` rather than inventing an unstyled one. */
export function tagClass(tag: string): string {
  const known = (UNDERLINE_TAGS as readonly string[]).includes(tag) ? tag : 'idea';
  return `${UNDERLINE_TAG_PREFIX}${known}`;
}

/**
 * The part of a stored annotation this module reads. The panel's `AnnotationView` is a superset,
 * so a caller passes the fetched list straight through without mapping.
 */
export interface UnderlineCandidate {
  id: string;
  tag: string;
  status: string;
  /** The 1-based inclusive lines the server relocated the passage to; null for a page remark. */
  line_range?: readonly number[] | null;
  /** The server could not find the passage any more (ticket 03 owns the relocation itself). */
  drifted?: boolean;
}

/** One validated underline: a 1-based inclusive line range plus the class it paints with. */
export interface AnnotationUnderline {
  id: string;
  tag: UnderlineTag;
  startLine: number;
  endLine: number;
  className: string;
}

/** Is this a pair of whole numbers describing `1 <= start <= end <= lineCount`? */
function validRange(range: readonly number[] | null | undefined, lineCount: number): range is [number, number] {
  if (!Array.isArray(range) || range.length !== 2) return false;
  const [start, end] = range as readonly number[];
  if (!Number.isInteger(start) || !Number.isInteger(end)) return false;
  if (start < 1 || end < start) return false;
  return end <= lineCount;
}

/**
 * The underlines to paint for `candidates` in a document of `lineCount` lines.
 *
 * Deliberately rejects rather than clamps: a range the API returned that the document cannot hold
 * is a fact about a stale response (the note changed under us), and clamping it would paint an
 * underline over text the remark was never about.
 */
export function annotationUnderlines(
  candidates: readonly UnderlineCandidate[],
  lineCount: number,
): AnnotationUnderline[] {
  const underlines: AnnotationUnderline[] = [];
  for (const candidate of candidates) {
    if (candidate.status !== 'open') continue;
    if (candidate.drifted === true) continue;
    if (!validRange(candidate.line_range, lineCount)) continue;
    const [startLine, endLine] = candidate.line_range as [number, number];
    const tag = (UNDERLINE_TAGS as readonly string[]).includes(candidate.tag)
      ? (candidate.tag as UnderlineTag)
      : 'idea';
    underlines.push({
      id: candidate.id,
      tag,
      startLine,
      endLine,
      className: `${UNDERLINE_CLASS} ${tagClass(candidate.tag)}`,
    });
  }
  return underlines;
}

/**
 * The current underline source of truth: the note in front, and its open remarks.
 *
 * Both halves are stored together on purpose. "These remarks" without "this note" would let one
 * note's line numbers paint over another note's text, which is the one failure this feature
 * cannot survive.
 */
export class AnnotationUnderlineStore {
  private path: string | null = null;
  private items: readonly UnderlineCandidate[] = [];
  private readonly listeners = new Set<() => void>();

  /** The note the stored remarks belong to; null when no note is in front. */
  get notePath(): string | null {
    return this.path;
  }

  /** The remarks themselves, as the last load returned them. */
  get candidates(): readonly UnderlineCandidate[] {
    return this.items;
  }

  /** How many editors are currently listening — the observable behind "no listener residue". */
  get listenerCount(): number {
    return this.listeners.size;
  }

  /** Replace the whole source of truth and tell every editor to repaint. */
  set(notePath: string | null, candidates: readonly UnderlineCandidate[]): void {
    this.path = notePath;
    this.items = candidates;
    this.notify();
  }

  /** Forget everything: no note is open, or the note we knew about was renamed away. */
  clear(): void {
    this.set(null, []);
  }

  /** Listen for changes; the returned function detaches this one listener. */
  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private notify(): void {
    // Copy first: a listener may unsubscribe while we iterate (an editor closing mid-repaint).
    for (const listener of [...this.listeners]) listener();
  }

  /** Drop every listener. The plugin calls this on unload. */
  dispose(): void {
    this.listeners.clear();
    this.path = null;
    this.items = [];
  }
}
