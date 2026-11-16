import { describe, expect, it } from 'vitest';
import { formatDuration, splitTool, summariseArguments, toolLabel, traceSummary } from '../traceText';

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
