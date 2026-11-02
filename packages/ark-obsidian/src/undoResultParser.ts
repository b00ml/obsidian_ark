export interface UndoToolResult {
  isError: boolean;
  text: string;
}

export type UndoOutcome =
  | { kind: 'ok'; undone: { sha: string; newSha: string }[] }
  | { kind: 'conflict'; files: string[]; message: string }
  | { kind: 'error'; message: string };

// Core's `undo` replies "undid <sha> in <new sha>" per commit; a conflict is a tool error
// reading "... conflicts with later edits in: <file>, <file>. Nothing was overwritten; ...".
const UNDID = /^undid ([0-9a-f]+) in ([0-9a-f]+)$/;
const CONFLICT = /conflicts with later edits in: (.+?)\. Nothing was overwritten/;

export function parseUndoResult({ isError, text }: UndoToolResult): UndoOutcome {
  if (isError) {
    const conflict = CONFLICT.exec(text);
    if (conflict) {
      return { kind: 'conflict', files: conflict[1].split(', '), message: text };
    }
    return { kind: 'error', message: text };
  }
  const undone = text
    .split('\n')
    .map((line) => UNDID.exec(line.trim()))
    .filter((m): m is RegExpExecArray => m !== null)
    .map((m) => ({ sha: m[1], newSha: m[2] }));
  return { kind: 'ok', undone };
}
