/**
 * Word-level diff for mixed CJK + Latin lines.
 *
 * Tokenization is script-aware so a two-character Chinese edit highlights only those characters:
 *  - Latin words and numbers stay whole (word granularity, split on whitespace);
 *  - CJK ideographs, kana and hangul split per character;
 *  - contiguous punctuation (Western or full-width) groups into one run;
 *  - whitespace groups into runs.
 *
 * Alignment is a classic LCS over the token sequences; unmatched tokens are the deletions and
 * insertions. Input is per-line text, so the quadratic table stays tiny for real note lines.
 */

export type WordTokenKind = 'cjk' | 'word' | 'space' | 'punct';

export interface WordToken {
  text: string;
  kind: WordTokenKind;
}

export interface WordSegment {
  text: string;
  kind: 'same' | 'add' | 'del';
}

const CJK_CHAR = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u;
const WORD_CHAR = /[\p{L}\p{N}_]/u;

function charKind(ch: string): WordTokenKind {
  if (/\s/u.test(ch)) return 'space';
  if (CJK_CHAR.test(ch)) return 'cjk';
  if (WORD_CHAR.test(ch)) return 'word';
  return 'punct';
}

/** Script-aware token stream of one line of text. */
export function tokenizeWords(text: string): WordToken[] {
  const tokens: WordToken[] = [];
  let currentText = '';
  let currentKind: WordTokenKind | null = null;
  const flush = () => {
    if (currentKind !== null) tokens.push({ text: currentText, kind: currentKind });
    currentText = '';
    currentKind = null;
  };
  for (const ch of text) {
    const kind = charKind(ch);
    if (kind === 'cjk') {
      // Every ideograph stands alone, so single-character edits light up alone.
      flush();
      tokens.push({ text: ch, kind });
      continue;
    }
    if (kind === currentKind) currentText += ch;
    else {
      flush();
      currentText = ch;
      currentKind = kind;
    }
  }
  flush();
  return tokens;
}

/**
 * Longest-common-subsequence flags: `keepA[i]` / `keepB[j]` mark items that the two sequences
 * share. Deterministic tie-breaking (prefer advancing `a`) keeps results stable.
 */
export function lcsFlags<T>(
  a: T[],
  b: T[],
  eq: (x: T, y: T) => boolean,
): { keepA: boolean[]; keepB: boolean[] } {
  const n = a.length;
  const m = b.length;
  const keepA: boolean[] = new Array(n).fill(false);
  const keepB: boolean[] = new Array(m).fill(false);
  if (n === 0 || m === 0 || n * m > 4_000_000) return { keepA, keepB };

  const stride = m + 1;
  const table = new Int32Array((n + 1) * stride);
  for (let i = n - 1; i >= 0; i -= 1) {
    for (let j = m - 1; j >= 0; j -= 1) {
      table[i * stride + j] = eq(a[i], b[j])
        ? table[(i + 1) * stride + j + 1] + 1
        : Math.max(table[(i + 1) * stride + j], table[i * stride + j + 1]);
    }
  }
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (eq(a[i], b[j])) {
      keepA[i] = true;
      keepB[j] = true;
      i += 1;
      j += 1;
    } else if (table[(i + 1) * stride + j] >= table[i * stride + j + 1]) i += 1;
    else j += 1;
  }
  return { keepA, keepB };
}

/** Collapse a token stream plus keep-flags into same/add/del segments. */
function collapse(tokens: WordToken[], keep: boolean[], changed: 'add' | 'del'): WordSegment[] {
  const segments: WordSegment[] = [];
  let text = '';
  let kind: WordSegment['kind'] | null = null;
  const flush = () => {
    if (kind !== null) segments.push({ text, kind });
    text = '';
    kind = null;
  };
  for (let i = 0; i < tokens.length; i += 1) {
    const segmentKind: WordSegment['kind'] = keep[i] ? 'same' : changed;
    if (segmentKind === kind) text += tokens[i].text;
    else {
      flush();
      text = tokens[i].text;
      kind = segmentKind;
    }
  }
  flush();
  return segments;
}

/** Word-level comparison of two versions of one line. */
export function diffWords(before: string, after: string): { old: WordSegment[]; new: WordSegment[] } {
  const oldTokens = tokenizeWords(before);
  const newTokens = tokenizeWords(after);
  const { keepA, keepB } = lcsFlags(oldTokens, newTokens, (x, y) => x.text === y.text && x.kind === y.kind);
  return { old: collapse(oldTokens, keepA, 'del'), new: collapse(newTokens, keepB, 'add') };
}
