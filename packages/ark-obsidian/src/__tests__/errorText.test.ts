import { describe, expect, it } from 'vitest';
import { ACTION_LABELS, describeError } from '../errorText';

describe('describeError', () => {
  it('keeps the budget advice out of the server message', () => {
    const error = describeError('budget', 'Session token limit reached (82705/80000)');
    expect(error.title).toBe('这一轮的额度用完了');
    expect(error.hint).toContain('session_tokens');
    // The message is rendered separately, so the hint must not repeat it.
    expect(error.hint).not.toContain('Session token limit reached');
    expect(error.action).toBe('new-conversation');
  });

  it('does not depend on the message for its advice', () => {
    expect(describeError('budget', '  ').hint).toBe(describeError('budget', 'x').hint);
  });

  it('points a misconfigured server at the settings', () => {
    const error = describeError('configuration', 'no chat model configured');
    expect(error.action).toBe('settings');
    expect(error.hint).toContain('ark.toml');
  });

  it('offers a retry for a model failure', () => {
    const error = describeError('model', 'model error: rate limited');
    expect(error.title).toBe('模型调用失败');
    expect(error.hint).toContain('chat_api_base');
    expect(error.action).toBe('retry');
  });

  it('falls back to the message as the title for unknown codes', () => {
    const error = describeError('something-new', 'tool exploded');
    expect(error.title).toBe('tool exploded');
    expect(error.action).toBe('retry');
  });

  it('still has a title when an unknown code carries no message', () => {
    expect(describeError('something-new', '').title).toBe('运行出错');
  });

  it('labels every action it can offer', () => {
    expect(Object.keys(ACTION_LABELS).sort()).toEqual(['new-conversation', 'retry', 'settings']);
  });
});
