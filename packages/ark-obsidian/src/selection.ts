/**
 * 划词捕获: everything the selection surface knows about one selected passage, derived from
 * plain text plus a pair of positions.
 *
 * The four actions need four different views of the same selection, and all of them are pure
 * functions of the note's text:
 *
 *  - `加批注` / `删减` store an *anchor* (`exact` + 32 characters of context + the nearest
 *    heading + the line range it occupied). The contract caps that context at 32 characters
 *    (`ark_core.annotations.CONTEXT_CHARS`), so the same number lives here.
 *  - `快捷润色` sends the passage plus a paragraph either side as prompt context.
 *  - `在下方插入` needs the end of the paragraph the selection sits in, not the end of the
 *    selection: inserting mid-sentence would split the writer's prose.
 *  - `添加到对话` needs a snippet short enough for the workbench block (`ark_agent.projection`
 *    caps it at 200 characters), so the chip shows exactly what the agent will read.
 *
 * Written without importing `obsidian`, like `workbenchFocus` / `inlineRewrite`, so every rule
 * below is testable without a host. The shell hands in `Editor` positions; the reading view,
 * which has no editor, hands in the DOM's selected text instead (`selectionContextAt`).
 */

/** One position in a note, 0-based line and character — Obsidian's `EditorPosition`. */
export interface TextPos {
  line: number;
  ch: number;
}

/** The anchor's context width; the same number `ark_core.annotations` uses. */
export const ANCHOR_CONTEXT_CHARS = 32;
/** How much prose either side of the passage the rewrite prompt carries (spec: 200–300). */
export const REWRITE_CONTEXT_CHARS = 300;
/** What the workbench block will keep of an attachment snippet. */
export const ATTACHMENT_SNIPPET_CHARS = 200;

/**
 * One captured selection: the passage, where it sits, what surrounds it, and where a
 * paragraph inserted "below" it belongs.
 */
export interface SelectionContext {
  /** The note the passage belongs to, vault-relative. */
  path: string;
  /** The passage itself, with the selection's leading/trailing whitespace removed. */
  text: string;
  /** The passage's span, ready for `editor.replaceRange(rewritten, range.from, range.to)`. */
  range: { from: TextPos; to: TextPos };
  /** The 1-based inclusive lines the passage covers (the anchor's `line_hint`). */
  lineHint: [number, number];
  /** Up to `ANCHOR_CONTEXT_CHARS` of text either side, for relocating the passage later. */
  prefix: string;
  suffix: string;
  /** The nearest Markdown heading above the passage, or null when the note has none. */
  heading: string | null;
  /** Up to `REWRITE_CONTEXT_CHARS` of prose before/after, snapped to a line boundary. */
  contextBefore: string;
  contextAfter: string;
  /** Where `在下方插入` puts the suggestion: the end of the selection's paragraph. */
  insertAt: TextPos;
}

/** The anchor as `POST /v1/annotations` takes it (`ark_agent.contracts.AnnotationAnchor`). */
export interface SelectionAnchor {
  exact: string;
  prefix: string;
  suffix: string;
  heading: string | null;
  line_hint: [number, number];
  base_hash: string;
}

/** The offset at which each line starts. `\n`-separated, exactly like `editor.getValue()`. */
function lineOffsets(text: string): number[] {
  const offsets = [0];
  for (let i = 0; i < text.length; i += 1) {
    if (text[i] === '\n') offsets.push(i + 1);
  }
  return offsets;
}

/** The character offset of a position inside the document, or null when its line does not exist. */
function offsetIn(offsets: number[], text: string, pos: TextPos): number | null {
  if (pos.line < 0 || pos.line >= offsets.length) return null;
  const start = offsets[pos.line];
  const next = pos.line + 1 < offsets.length ? offsets[pos.line + 1] - 1 : text.length;
  // A `ch` past the end of its line is normal (a caret at the line's end reports line length),
  // and clamping it keeps the range inside the note.
  const ch = Math.max(0, Math.min(pos.ch, next - start));
  return start + ch;
}

/** The position of a character offset. */
function posOf(offsets: number[], offset: number): TextPos {
  let line = 0;
  while (line + 1 < offsets.length && offsets[line + 1] <= offset) line += 1;
  return { line, ch: offset - offsets[line] };
}

/**
 * The nearest Markdown heading above `line` (0-based), or null.
 *
 * The anchor keeps it because a passage that moved with its section is still findable by
 * section even after the surrounding prose changed.
 */
function headingAbove(text: string, line: number): string | null {
  const lines = text.split('\n');
  for (let index = Math.min(line, lines.length - 1); index >= 0; index -= 1) {
    const match = /^#{1,6}\s+(.*\S)\s*$/.exec(lines[index]);
    if (match) return match[1];
  }
  return null;
}

/**
 * The last line (0-based) of the paragraph block that contains `line`.
 *
 * "Paragraph" is the blank-line-delimited block, which is what a writer means by "below this
 * paragraph": a list or a quote keeps its own lines and the insertion lands after all of them.
 */
function paragraphEnd(text: string, line: number): number {
  const lines = text.split('\n');
  let last = Math.max(0, Math.min(line, lines.length - 1));
  while (last + 1 < lines.length && lines[last + 1].trim() !== '') last += 1;
  return last;
}

/**
 * Trim a context window to its first line boundary, when doing so keeps most of it.
 *
 * A prompt that starts mid-word reads worse than a slightly shorter one that starts at the
 * beginning of a line; the 60-character floor keeps a one-word first line from eating a window
 * that was mostly useful.
 */
function snapToLineStart(fragment: string): string {
  const at = fragment.indexOf('\n');
  if (at < 0 || at + 1 > fragment.length - 60) return fragment;
  return fragment.slice(at + 1);
}

/** The same rule for a window that ends mid-line. */
function snapToLineEnd(fragment: string): string {
  const at = fragment.lastIndexOf('\n');
  if (at < 0 || at < 60) return fragment;
  return fragment.slice(0, at);
}

/**
 * Capture the selection between two positions of `noteText`.
 *
 * Returns null when there is nothing to capture: an empty range, a range that is only
 * whitespace, or positions that fall outside the note. A surface that shows a bar for "no
 * passage" would offer four actions that can only fail.
 */
export function selectionContext(
  noteText: string,
  from: TextPos,
  to: TextPos,
  path: string,
): SelectionContext | null {
  if (noteText === '') return null;
  const offsets = lineOffsets(noteText);
  const fromOffset = offsetIn(offsets, noteText, from);
  const toOffset = offsetIn(offsets, noteText, to);
  // A line outside the note is a stale position (the note shrank under the selection). Clamping
  // it would capture whatever now sits at the end — prose the user never selected — so this
  // refuses instead, and the caller says the selection is gone.
  if (fromOffset === null || toOffset === null) return null;
  let start = fromOffset;
  let end = toOffset;
  if (end < start) [start, end] = [end, start];
  if (end === start) return null;

  // Trim the edges: an anchor whose `exact` starts or ends on whitespace stops matching the
  // note as soon as a hand edit re-wraps the line around it.
  const raw = noteText.slice(start, end);
  const trimmed = raw.trim();
  if (trimmed === '') return null;
  start += raw.length - raw.trimStart().length;
  end = start + trimmed.length;

  const text = noteText.slice(start, end);
  const fromPos = posOf(offsets, start);
  const toPos = posOf(offsets, end);
  const lastLine = paragraphEnd(noteText, toPos.ch === 0 && toPos.line > fromPos.line ? toPos.line - 1 : toPos.line);
  const lines = noteText.split('\n');
  return {
    path,
    text,
    range: { from: fromPos, to: toPos },
    lineHint: [fromPos.line + 1, posOf(offsets, end - 1).line + 1],
    prefix: noteText.slice(Math.max(0, start - ANCHOR_CONTEXT_CHARS), start),
    suffix: noteText.slice(end, end + ANCHOR_CONTEXT_CHARS),
    heading: headingAbove(noteText, fromPos.line),
    contextBefore: snapToLineStart(
      noteText.slice(Math.max(0, start - REWRITE_CONTEXT_CHARS), start),
    ),
    contextAfter: snapToLineEnd(noteText.slice(end, end + REWRITE_CONTEXT_CHARS)),
    insertAt: { line: lastLine, ch: (lines[lastLine] ?? '').length },
  };
}

/**
 * Capture a passage when the host only has its text — the reading view, which has no editor.
 *
 * The passage is located in the note as-is: Obsidian renders Markdown, so a selection that
 * spans emphasised text does not appear verbatim in the source. A caller that gets null must
 * say so rather than store an annotation nobody can ever relocate.
 */
export function selectionContextAt(
  noteText: string,
  selected: string,
  path: string,
  hintLine = 1,
): SelectionContext | null {
  const needle = selected.trim();
  if (needle === '' || noteText === '') return null;
  const offsets = lineOffsets(noteText);
  // Search from the hinted line when the caller has one, so a repeated sentence locates its own
  // occurrence; an unusable hint simply starts at the top of the note.
  const hintOffset = offsetIn(offsets, noteText, { line: Math.max(0, hintLine - 1), ch: 0 }) ?? 0;
  let at = noteText.indexOf(needle, hintOffset);
  if (at < 0) at = noteText.indexOf(needle);
  if (at < 0) return null;
  const start = posOf(offsets, at);
  const end = posOf(offsets, at + needle.length);
  return selectionContext(noteText, start, end, path);
}

/**
 * The anchor a stored annotation keeps.
 *
 * `base_hash` stays empty: the hash is the note's content hash, which the *server* computes
 * when it answers, and a host-side guess would only disagree with it. An empty hash means
 * "unknown", which is what the anchoring rules already handle.
 */
export function anchorOf(context: SelectionContext): SelectionAnchor {
  return {
    exact: context.text,
    prefix: context.prefix,
    suffix: context.suffix,
    heading: context.heading,
    line_hint: [context.lineHint[0], context.lineHint[1]],
    base_hash: '',
  };
}

/** The snippet an attachment carries: what the agent will actually read, ellipsis included. */
export function attachmentSnippet(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim();
  if (flat.length <= ATTACHMENT_SNIPPET_CHARS) return flat;
  return `${flat.slice(0, ATTACHMENT_SNIPPET_CHARS - 1)}…`;
}

/** The composited text `在下方插入` writes: a blank line, then the suggestion. */
export function insertBelowText(rewritten: string): string {
  return `\n\n${rewritten}`;
}

/**
 * The slice of Obsidian's `Editor` a capture reads: its selections and its text.
 *
 * Structural on purpose — the module stays free of the `obsidian` import, so the capture rules
 * are unit-testable against a two-method object, while the shell hands in the real editor.
 */
export interface EditorReading {
  listSelections(): Array<{ anchor: TextPos; head: TextPos }>;
  getValue(): string;
}

/** The selection the editor currently has, or null when the caret is collapsed / absent. */
export function captureSelection(editor: EditorReading, path: string): SelectionContext | null {
  const selection = editor.listSelections()[0];
  if (!selection) return null;
  const { anchor, head } = selection;
  if (anchor.line === head.line && anchor.ch === head.ch) return null;
  return selectionContext(editor.getValue(), anchor, head, path);
}
