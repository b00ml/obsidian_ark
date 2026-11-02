export const UNKNOWN_VIA = '未知';

export type MemoryStatus = 'inferred' | 'confirmed';

export interface MemoryEntry {
  id: string;
  kind: string;
  status: MemoryStatus;
  updated: string;
  /** The entry body: what the memory says. */
  text: string;
  /** The user's own words, when recorded. */
  quote: string;
  source: string;
  /** Channel (host) that confirmed it; null for inferred entries and for those confirmed before the field existed. */
  confirmedVia: string | null;
  /** Id of the entry this one would replace, or ''. */
  supersedes: string;
}

export interface DowngradeResult {
  id: string;
  ok: boolean;
  message: string;
}

/** Split text holding one or more concatenated JSON values (an array, or one object per MCP block). */
function jsonValues(text: string): unknown[] {
  const values: unknown[] = [];
  let depth = 0;
  let start = -1;
  let inString = false;
  let escaped = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inString) {
      if (escaped) escaped = false;
      else if (ch === '\\') escaped = true;
      else if (ch === '"') inString = false;
    } else if (ch === '"') {
      inString = true;
    } else if (ch === '{' || ch === '[') {
      if (depth === 0) start = i;
      depth++;
    } else if ((ch === '}' || ch === ']') && depth > 0) {
      depth--;
      if (depth === 0) {
        try {
          values.push(JSON.parse(text.slice(start, i + 1)));
        } catch {
          // Not JSON after all; skip this span.
        }
      }
    }
  }
  return values;
}

/** Frontmatter fields and body of an entry file, or null when it is not one. */
function parseEntryFile(content: string): { fields: Record<string, string>; body: string } | null {
  const normalized = content.replace(/\r\n/g, '\n');
  if (!normalized.startsWith('---\n')) return null;
  const end = normalized.indexOf('\n---\n', 3);
  if (end === -1) return null;
  const fields: Record<string, string> = {};
  for (const line of normalized.slice(4, end + 1).split('\n')) {
    const sep = line.indexOf(': ');
    if (sep === -1) continue;
    const raw = line.slice(sep + 2);
    let value = raw;
    if (raw.startsWith('"')) {
      try {
        value = String(JSON.parse(raw));
      } catch {
        value = raw;
      }
    }
    fields[line.slice(0, sep)] = value;
  }
  return { fields, body: normalized.slice(end + 5).trim() };
}

/** Entries from the text of Core's `search_memory` result. Hits that cannot be read are skipped. */
export function parseMemoryHits(text: string): MemoryEntry[] {
  const entries: MemoryEntry[] = [];
  for (const value of jsonValues(text)) {
    for (const hit of Array.isArray(value) ? value : [value]) {
      if (!hit || typeof hit !== 'object') continue;
      const { id, content, confirmed_via: via } = hit as Record<string, unknown>;
      if (typeof id !== 'string' || typeof content !== 'string') continue;
      const parsed = parseEntryFile(content);
      if (!parsed) continue;
      const { fields, body } = parsed;
      const confirmedVia = typeof via === 'string' && via ? via : fields.confirmed_via || null;
      entries.push({
        id,
        kind: fields.kind ?? '',
        status: fields.status === 'confirmed' ? 'confirmed' : 'inferred',
        updated: fields.updated ?? '',
        text: body,
        quote: fields.quote ?? '',
        source: fields.source ?? '',
        confirmedVia,
        supersedes: fields.supersedes ?? '',
      });
    }
  }
  return entries;
}

export function groupByStatus(entries: MemoryEntry[]): Record<MemoryStatus, MemoryEntry[]> {
  return {
    inferred: entries.filter((e) => e.status === 'inferred'),
    confirmed: entries.filter((e) => e.status === 'confirmed'),
  };
}

/** Channels for the filter dropdown: those on confirmed entries, sorted, with "unknown" last when needed. */
export function channelOptions(entries: MemoryEntry[]): string[] {
  const confirmed = entries.filter((e) => e.status === 'confirmed');
  const channels = [...new Set(confirmed.map((e) => e.confirmedVia).filter((v): v is string => !!v))].sort();
  if (confirmed.some((e) => !e.confirmedVia)) channels.push(UNKNOWN_VIA);
  return channels;
}

/** An empty channel keeps everything; otherwise only confirmed entries confirmed through that channel. */
export function filterByChannel(entries: MemoryEntry[], channel: string): MemoryEntry[] {
  if (!channel) return entries;
  return entries.filter(
    (e) => e.status === 'confirmed' && (channel === UNKNOWN_VIA ? !e.confirmedVia : e.confirmedVia === channel),
  );
}

/** Candidate id -> the older entry it would replace, for candidates whose old entry is in the list. */
export function pairReplacements(entries: MemoryEntry[]): Map<string, MemoryEntry> {
  const byId = new Map(entries.map((e) => [e.id, e]));
  const pairs = new Map<string, MemoryEntry>();
  for (const e of entries) {
    const old = e.supersedes ? byId.get(e.supersedes) : undefined;
    if (old) pairs.set(e.id, old);
  }
  return pairs;
}

export function downgradeSummary(results: DowngradeResult[]): string {
  const done = results.filter((r) => r.ok).length;
  const failed = results.filter((r) => !r.ok);
  let text = `${done} downgraded to inferred.`;
  if (failed.length > 0) {
    text = `${done} downgraded, ${failed.length} failed. ${failed.map((r) => `${r.id}: ${r.message}`).join('; ')}`;
  }
  return text;
}
