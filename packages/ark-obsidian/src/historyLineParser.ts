export interface HistoryEntry {
  sha: string;
  date: string;
  subject: string;
  source: string;
  summary: string;
  diff?: string;
}

// Row format of Core's `history` tool: SHA[:8]\tYYYY-MM-DD\tsubject, optionally followed by the diff.
const ROW = /^([0-9a-f]{8})\t(\d{4}-\d{2}-\d{2})\t(.*)$/;
const SUBJECT = /^ark\(([^)]*)\):\s*(.*)$/;

export function parseHistory(text: string): HistoryEntry[] {
  const entries: HistoryEntry[] = [];
  let diffLines: string[] = [];

  const closeDiff = () => {
    const last = entries[entries.length - 1];
    if (last && diffLines.length > 0) {
      const diff = diffLines.join('\n').replace(/\s+$/, '');
      if (diff) last.diff = diff;
    }
    diffLines = [];
  };

  for (const line of text.split('\n')) {
    const row = ROW.exec(line);
    if (row) {
      closeDiff();
      const [, sha, date, subject] = row;
      const parts = SUBJECT.exec(subject);
      entries.push({
        sha,
        date,
        subject,
        source: parts ? parts[1] : '',
        summary: parts ? parts[2] : subject,
      });
    } else if (entries.length > 0) {
      diffLines.push(line);
    }
  }
  closeDiff();
  return entries;
}
