import { describe, expect, it } from 'vitest';
import { actionArgumentsText, failoverNoticeText, formatDuration, formatTokens, splitTool, summariseArguments, toolLabel, traceSummary } from '../traceText';

describe('splitTool', () => {
  it('splits an MCP tool id into server and tool', () => {
    expect(splitTool('mcp__ark-core__search')).toEqual({ server: 'ark-core', name: 'search' });
  });

  it('keeps a tool whose own name contains a separator', () => {
    expect(splitTool('mcp__demo__append_record')).toEqual({ server: 'demo', name: 'append_record' });
  });

  it('leaves a built-in tool whole', () => {
    expect(splitTool('ark_load_skill')).toEqual({ server: null, name: 'ark_load_skill' });
  });
});

describe('toolLabel', () => {
  it('names a known tool in the user\'s words', () => {
    expect(toolLabel('mcp__ark-core__search')).toBe('检索');
    expect(toolLabel('ark_load_skill')).toBe('技能');
  });

  it('falls back to the tool\'s own name', () => {
    expect(toolLabel('mcp__demo__append_record')).toBe('append_record');
  });
});

describe('summariseArguments', () => {
  it('lists the first two arguments', () => {
    const raw = JSON.stringify({ path: '笔记/三体.md', find: '## 相关', replace: 'x' });
    expect(summariseArguments(raw)).toBe('path=笔记/三体.md · find=## 相关');
  });

  it('collapses whitespace in a value and truncates long ones', () => {
    const raw = JSON.stringify({ content: 'line one\nline two ' + 'x'.repeat(80) });
    const summary = summariseArguments(raw);
    expect(summary).not.toContain('\n');
    expect(summary.endsWith('…')).toBe(true);
    expect(summary.length).toBeLessThan(60);
  });

  it('has nothing to say about empty arguments', () => {
    expect(summariseArguments('')).toBe('');
    expect(summariseArguments('  {}  ')).toBe('');
  });

  it('shows the raw text when the arguments are not JSON', () => {
    expect(summariseArguments('{"path": "笔记/')).toBe('{"path": "笔记/');
  });

  it('describes arrays and numbers without breaking', () => {
    expect(summariseArguments(JSON.stringify({ limit: 20, tags: ['a', 'b'] }))).toBe('limit=20 · tags=["a","b"]');
  });
});

describe('traceSummary', () => {
  it('counts steps and tool calls', () => {
    expect(traceSummary(4, 5)).toBe('运行轨迹 · 4 步 · 5 次工具');
  });

  it('calls out failures', () => {
    expect(traceSummary(2, 3, 1)).toBe('运行轨迹 · 2 步 · 3 次工具 · 1 次失败');
  });

  it('omits a count it does not have yet', () => {
    expect(traceSummary(0, 1)).toBe('运行轨迹 · 1 次工具');
  });

  it('adds what the turn cost once the snapshots report it', () => {
    expect(traceSummary(4, 5, 0, { durationMs: 5200, inputTokens: 23304, outputTokens: 426 })).toBe(
      '运行轨迹 · 4 步 · 5 次工具 · 5.2s · 23.3k/426 tok'
    );
  });

  it('leaves out a total that is still zero', () => {
    expect(traceSummary(1, 0, 0, { durationMs: 0, inputTokens: 0, outputTokens: 0 })).toBe(
      '运行轨迹 · 1 步'
    );
  });
});

describe('formatTokens', () => {
  it('keeps small numbers exact and shortens thousands', () => {
    expect(formatTokens(23304, 426)).toBe('23.3k/426 tok');
    expect(formatTokens(999, 12)).toBe('999/12 tok');
  });

  it('drops a zero side rather than printing 0k', () => {
    expect(formatTokens(23000, 0)).toBe('23k tok');
  });

  it('says nothing when neither side is known', () => {
    expect(formatTokens(undefined, undefined)).toBe('');
  });
});

describe('formatDuration', () => {
  it('reads as milliseconds, seconds, then minutes', () => {
    expect(formatDuration(420)).toBe('420ms');
    expect(formatDuration(1400)).toBe('1.4s');
    expect(formatDuration(124000)).toBe('2m04s');
  });

  it('says nothing when the duration is unknown', () => {
    expect(formatDuration(undefined)).toBe('');
  });
});

describe('actionArgumentsText', () => {
  // The server sends a JSON object in `ark.pending_action`, the same shape `ark.tool_call`
  // carries. The card used to call `.trim()` on it, threw, and never built its buttons - so the
  // user saw a confirmation they could not answer. These pin the shapes that actually arrive.
  it('renders the object the server really sends', () => {
    expect(actionArgumentsText({ text: 'x' })).toBe('{\n  "text": "x"\n}');
  });

  it('keeps an empty object out of the card', () => {
    expect(actionArgumentsText({})).toBe('');
    expect(actionArgumentsText('{}')).toBe('');
    expect(actionArgumentsText('   ')).toBe('');
  });

  it('takes a string too, because a restored state may still hold one', () => {
    expect(actionArgumentsText('{"path":"a.md"}')).toBe('{"path":"a.md"}');
  });

  it('never throws on the values that used to break the card', () => {
    expect(actionArgumentsText(undefined)).toBe('');
    expect(actionArgumentsText(null)).toBe('');
    const cyclic: Record<string, unknown> = {};
    cyclic.self = cyclic;
    expect(actionArgumentsText(cyclic)).toBe('');
  });
});

describe('summariseArguments over the wire shapes', () => {
  it('summarises the parsed object the server actually sends', () => {
    expect(summariseArguments({ path: '笔记/A.md', range: [1, 2] })).toBe('path=笔记/A.md · range=[1,2]');
  });

  it('still reads a raw JSON string - a broken call shows its own raw text', () => {
    expect(summariseArguments('{"path":"a.md"}')).toBe('path=a.md');
    expect(summariseArguments('not json at all')).toBe('not json at all');
  });

  it('an empty object means no arguments, either shape', () => {
    expect(summariseArguments({})).toBe('');
    expect(summariseArguments('{}')).toBe('');
    expect(summariseArguments(undefined)).toBe('');
  });
});

describe('failoverNoticeText', () => {
  it('reads 原模型 → 备选, then the reason and the category, in one quiet line', () => {
    expect(failoverNoticeText({
      failedModel: 'primary-model',
      nextModel: 'backup-model',
      category: 'upstream',
      detail: '上游 503',
    })).toBe('容灾切换 · 原模型 primary-model → 备选 backup-model · 原因 上游 503 · 类别 upstream');
  });

  it('leaves the 备选 out when no candidate remained', () => {
    expect(failoverNoticeText({
      failedModel: 'primary-model',
      nextModel: null,
      category: 'empty',
      detail: '流结束但没有输出',
    })).toBe('容灾切换 · 原模型 primary-model · 原因 流结束但没有输出 · 类别 empty');
  });
});
