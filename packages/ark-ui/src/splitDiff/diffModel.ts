/**
 * Shared diff model for `SplitDiffView`.
 *
 * Both supported inputs — raw unified diff text and structured before/after pairs — normalize
 * into the same shape: per-file sections (`DiffFile`) with hunks of paired left/right cells
 * (`DiffRow`). A paired row shows the old line on the left and the new line on the right; a
 * `null` side means "nothing on this side" (new file, deleted file, unmatched line count).
 */

export type DiffFileStatus = 'added' | 'deleted' | 'modified';

export interface DiffCell {
  kind: 'context' | 'add' | 'del';
  text: string;
}

export interface DiffRow {
  left: DiffCell | null;
  right: DiffCell | null;
}

export interface DiffHunk {
  /** Raw `@@ ... @@` header, or '' for hunks synthesized from structured input. */
  header: string;
  rows: DiffRow[];
}

export interface DiffFile {
  path: string;
  oldPath: string | null;
  status: DiffFileStatus;
  hunks: DiffHunk[];
}

/** Pair a run of deleted lines with a run of added lines index-wise; the longer run keeps single-sided rows. */
export function pairRun(dels: string[], adds: string[]): DiffRow[] {
  const rows: DiffRow[] = [];
  const count = Math.max(dels.length, adds.length);
  for (let i = 0; i < count; i += 1) {
    rows.push({
      left: i < dels.length ? { kind: 'del', text: dels[i] } : null,
      right: i < adds.length ? { kind: 'add', text: adds[i] } : null,
    });
  }
  return rows;
}

const DIFF_GIT = /^diff --git a\/(.*) b\/(.*)$/;

/**
 * Parse a unified diff (git style) into per-file sections. Lines outside any file header are
 * ignored; hunks that appear before any `diff --git` line still render, grouped into one
 * synthetic section. Anything that is not a diff (error text, "(no changes)") parses to `[]`,
 * which the view renders as its empty state.
 */
export function parseUnifiedDiff(text: string): DiffFile[] {
  if (text === '') return [];
  const files: DiffFile[] = [];
  let file: DiffFile | null = null;
  let hunk: DiffHunk | null = null;
  let dels: string[] = [];
  let adds: string[] = [];

  const flushPair = () => {
    if (hunk && (dels.length > 0 || adds.length > 0)) {
      hunk.rows.push(...pairRun(dels, adds));
    }
    dels = [];
    adds = [];
  };
  const closeFile = () => {
    if (file) {
      flushPair();
      files.push(file);
      file = null;
      hunk = null;
    }
  };
  const stripSide = (side: 'a' | 'b', body: string): string =>
    body.startsWith(`${side}/`) ? body.slice(2) : body;

  for (const line of text.split('\n')) {
    // Meta forms come first: `---`/`+++` share their prefixes with del/add lines.
    if (line.startsWith('diff --git ')) {
      closeFile();
      const match = DIFF_GIT.exec(line);
      file = {
        path: match ? match[2] : '',
        oldPath: match ? match[1] : null,
        status: 'modified',
        hunks: [],
      };
      continue;
    }
    if (line.startsWith('--- ')) {
      const body = line.slice(4);
      if (!file) continue;
      if (body === '/dev/null') {
        file.status = 'added';
        file.oldPath = null;
      } else {
        file.oldPath = stripSide('a', body);
      }
      continue;
    }
    if (line.startsWith('+++ ')) {
      const body = line.slice(4);
      if (!file) continue;
      if (body === '/dev/null') file.status = 'deleted';
      else file.path = stripSide('b', body);
      continue;
    }
    if (line.startsWith('new file mode')) {
      if (file) file.status = 'added';
      continue;
    }
    if (line.startsWith('deleted file mode')) {
      if (file) file.status = 'deleted';
      continue;
    }
    if (line.startsWith('rename from ')) {
      if (file) file.oldPath = line.slice('rename from '.length);
      continue;
    }
    if (line.startsWith('rename to ')) {
      if (file) file.path = line.slice('rename to '.length);
      continue;
    }
    if (line.startsWith('@@')) {
      flushPair();
      if (!file) file = { path: '', oldPath: null, status: 'modified', hunks: [] };
      hunk = { header: line, rows: [] };
      file.hunks.push(hunk);
      continue;
    }
    if (line.startsWith('\\')) continue; // "\ No newline at end of file"
    if (line.startsWith('+')) {
      adds.push(line.slice(1));
      continue;
    }
    if (line.startsWith('-')) {
      dels.push(line.slice(1));
      continue;
    }
    // Context (leading space), including bare empty lines inside a hunk.
    if (hunk) {
      flushPair();
      const body = line.startsWith(' ') ? line.slice(1) : line;
      hunk.rows.push({ left: { kind: 'context', text: body }, right: { kind: 'context', text: body } });
    }
  }
  closeFile();
  return files;
}
