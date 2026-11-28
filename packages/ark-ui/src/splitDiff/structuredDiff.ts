/**
 * Structured per-file before/after text pairs, normalized into the shared `DiffFile` model.
 *
 * Line pairing uses an LCS over whole lines (so untouched lines stay context), and inside each
 * rewritten block the deleted and added lines pair index-wise — exactly the same rows the
 * unified-diff parser produces, so the view renders both input forms identically.
 */

import { type DiffFile, type DiffFileStatus, type DiffRow, pairRun } from './diffModel';
import { lcsFlags } from './wordDiff';

export interface SplitDiffFileInput {
  path: string;
  /** Optional explicit status; inferred from empty sides when omitted. */
  status?: DiffFileStatus;
  /** Old content; missing/empty means the file is new. */
  before?: string;
  /** New content; missing/empty means the file was deleted. */
  after?: string;
}

function inferStatus(before: string, after: string): DiffFileStatus {
  if (before === '' && after !== '') return 'added';
  if (after === '' && before !== '') return 'deleted';
  return 'modified';
}

/** Split into lines, dropping the phantom empty segment one trailing `\n` produces. */
function splitLines(text: string): string[] {
  const lines = text === '' ? [] : text.split('\n');
  if (lines.length > 0 && lines[lines.length - 1] === '') lines.pop();
  return lines;
}

function pairLines(oldLines: string[], newLines: string[]): DiffRow[] {
  const { keepA, keepB } = lcsFlags(oldLines, newLines, (x, y) => x === y);
  const rows: DiffRow[] = [];
  let i = 0;
  let j = 0;
  while (i < oldLines.length || j < newLines.length) {
    const dels: string[] = [];
    const adds: string[] = [];
    while (i < oldLines.length && !keepA[i]) dels.push(oldLines[i++]);
    while (j < newLines.length && !keepB[j]) adds.push(newLines[j++]);
    rows.push(...pairRun(dels, adds));
    if (i < oldLines.length && j < newLines.length && keepA[i] && keepB[j]) {
      rows.push({
        left: { kind: 'context', text: oldLines[i] },
        right: { kind: 'context', text: newLines[j] },
      });
      i += 1;
      j += 1;
    }
  }
  return rows;
}

/** Turn structured per-file before/after pairs into the shared view model. */
export function diffStructuredFiles(inputs: SplitDiffFileInput[]): DiffFile[] {
  return inputs.map((input) => {
    const before = input.before ?? '';
    const after = input.after ?? '';
    return {
      path: input.path,
      oldPath: null,
      status: input.status ?? inferStatus(before, after),
      hunks: [
        {
          header: '',
          // An empty side carries no lines at all — not one phantom empty line.
          rows: pairLines(splitLines(before), splitLines(after)),
        },
      ],
    };
  });
}
