/**
 * Turning a turn's tool calls into one readable line each.
 *
 * The old panel printed five full cards per reply — raw tool ids, raw JSON arguments, raw result
 * bodies — which pushed the answer itself off screen. What a person needs from a trace is: which
 * action, on what, and whether it worked. The raw material is still there, one click away.
 *
 * Kept free of DOM and `obsidian` imports so it can be tested directly.
 */

/** Tool id → what it does, in the user's words. */
const LABELS: Record<string, string> = {
  read: '读取',
  search: '检索',
  write: '写入',
  patch: '修改',
  set_props: '属性',
  move: '移动',
  links: '双链',
  history: '历史',
  undo: '撤销',
  remember: '记忆',
  search_memory: '记忆检索',
  confirm: '确认',
  edit: '编辑',
  forget: '删除',
  checkpoint: '存档',
  resume: '续接',
  threads: '会话',
  recall: '回忆',
  ark_load_skill: '技能',
};

/**
 * Split `mcp__ark-core__search` into its server and its tool.
 *
 * Anything that is not an MCP id (`ark_load_skill`) is returned whole, with no server.
 */
export function splitTool(tool: string): { server: string | null; name: string } {
  const parts = tool.split('__').filter((part) => part !== '');
  if (parts.length >= 3 && parts[0] === 'mcp') {
    return { server: parts[1] ?? null, name: parts.slice(2).join('__') };
  }
  return { server: null, name: tool };
}

/** A short Chinese label for a tool id; unknown tools keep their own name. */
export function toolLabel(tool: string): string {
  const { name } = splitTool(tool);
  return LABELS[name] ?? name;
}

function shorten(value: unknown, maxValue: number): string {
  if (typeof value === 'string') {
    const flat = value.replace(/\s+/g, ' ').trim();
    return flat.length > maxValue ? `${flat.slice(0, maxValue - 1)}…` : flat;
  }
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (value === null) return 'null';
  const json = JSON.stringify(value);
  return json.length > maxValue ? `${json.slice(0, maxValue - 1)}…` : json;
}

/**
 * One line describing a tool call's arguments: `path=笔记/三体.md · find=## 相关`.
 *
 * The wire carries the arguments as a parsed object (`ark.tool_call`), and a restored
 * conversation may hold an empty placeholder. A JSON *string* is still accepted — a model
 * mistake or a truncated frame arrives exactly as that raw text, and a broken call is
 * exactly when the arguments matter.
 */
export function summariseArguments(raw: unknown, maxEntries = 2, maxValue = 32): string {
  if (raw === null || raw === undefined) return '';
  if (typeof raw !== 'string') {
    if (typeof raw === 'object' && !Array.isArray(raw)) {
      return summariseEntries(raw as Record<string, unknown>, maxEntries, maxValue);
    }
    return shorten(raw, maxValue * 2);
  }
  const text = raw.trim();
  if (text === '') return '';
  if (text === '{}') return '';

  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return shorten(text, maxValue * 2);
  }

  if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return shorten(parsed, maxValue * 2);
  }
  return summariseEntries(parsed as Record<string, unknown>, maxEntries, maxValue);
}

function summariseEntries(parsed: Record<string, unknown>, maxEntries: number, maxValue: number): string {
  const entries = Object.entries(parsed);
  if (entries.length === 0) return '';
  return entries
    .slice(0, maxEntries)
    .map(([key, value]) => `${key}=${shorten(value, maxValue)}`)
    .join(' · ');
}

/**
 * The arguments of a pending action, as text ready for a `<pre>`.
 *
 * A pending action arrives with its arguments as a JSON *object* (`ark.pending_action` sends the
 * same shape `ark.tool_call` does), while this module's other readers get a string. Normalising
 * here keeps one place that knows the difference: the card used to call `.trim()` on the object
 * and lose its buttons to the exception.
 */
export function actionArgumentsText(value: unknown, indent = 2): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') {
    const text = value.trim();
    return text === '{}' ? '' : text;
  }
  try {
    const rendered = JSON.stringify(value, null, indent);
    return rendered === undefined || rendered === '{}' ? '' : rendered;
  } catch {
    return '' // a cyclic or otherwise unserialisable value must not cost the reader the card
  }
}

/** What a turn spent and how long it took, as far as the snapshots have said so far. */
export interface TraceTotals {
  durationMs?: number;
  inputTokens?: number;
  outputTokens?: number;
}

/** One pre-first-delta model switch (`ark.failover`), as the trace line reads it. */
export interface FailoverNoticeText {
  failedModel: string;
  /** The candidate that took over; absent or null when no candidate remained. */
  nextModel?: string | null;
  category: string;
  detail: string;
}

/**
 * One quiet trace line for a failover: 原模型 → 备选（若在）→ 原因 → 类别.
 *
 * The switch succeeded — the turn goes on — so the line names what happened without any
 * failure colouring or alert styling; it renders as one muted line among the trace steps.
 */
export function failoverNoticeText(notice: FailoverNoticeText): string {
  const tail = [`原因 ${notice.detail}`, `类别 ${notice.category}`];
  if (notice.nextModel) {
    return `容灾切换 · 原模型 ${notice.failedModel} → 备选 ${notice.nextModel} · ${tail.join(' · ')}`;
  }
  return `容灾切换 · 原模型 ${notice.failedModel} · ${tail.join(' · ')}`;
}

/** The header line of a trace: how much work the turn did. */
export function traceSummary(
  step: number,
  toolCount: number,
  failures = 0,
  totals: TraceTotals = {}
): string {
  const parts = ['运行轨迹'];
  if (step > 0) parts.push(`${step} 步`);
  if (toolCount > 0) parts.push(`${toolCount} 次工具`);
  if (failures > 0) parts.push(`${failures} 次失败`);
  const duration = formatDuration(totals.durationMs);
  if (duration) parts.push(duration);
  const tokens = formatTokens(totals.inputTokens, totals.outputTokens);
  if (tokens) parts.push(tokens);
  return parts.join(' · ');
}

/** `426` / `23.3k`, or `23.3k/426` when both sides are known. */
export function formatTokens(input: number | undefined, output: number | undefined): string {
  const count = (value: number | undefined): string => {
    if (value === undefined || Number.isNaN(value) || value <= 0) return '';
    if (value < 1000) return String(Math.round(value));
    return `${(value / 1000).toFixed(1).replace(/\.0$/, '')}k`;
  };
  const left = count(input);
  const right = count(output);
  if (left && right) return `${left}/${right} tok`;
  if (left) return `${left} tok`;
  return '';
}

/** `420ms` / `1.4s` / `2m04s`, or '' when the duration is unknown or nothing has been timed yet. */
export function formatDuration(ms: number | undefined): string {
  if (ms === undefined || Number.isNaN(ms) || ms <= 0) return '';
  if (ms < 1000) return `${Math.round(ms)}ms`;
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`;
  const minutes = Math.floor(ms / 60000);
  const seconds = Math.round((ms % 60000) / 1000);
  return `${minutes}m${String(seconds).padStart(2, '0')}s`;
}
