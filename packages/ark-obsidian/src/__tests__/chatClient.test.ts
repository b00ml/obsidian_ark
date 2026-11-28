import { describe, expect, it, vi } from 'vitest';
import {
  chatFailureMessage,
  fetchModelTiers,
  listTurnFeedback,
  parseSSE,
  probeConnection,
  sendChatRequest,
  sendActionDecision,
  sendSteer,
  sendTurnFeedback,
  endSession,
  type SSEEvent,
} from '../chatClient';

describe('parseSSE', () => {
  async function collect(stream: ReadableStream<Uint8Array>): Promise<SSEEvent[]> {
    const events: SSEEvent[] = [];
    for await (const event of parseSSE(stream)) {
      events.push(event);
    }
    return events;
  }

  function makeStream(text: string): ReadableStream<Uint8Array> {
    return new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(text));
        controller.close();
      },
    });
  }

  it('parses standard data lines with text deltas', async () => {
    const text = `data: {"choices":[{"delta":{"content":"Hello"}}]}\n\ndata: {"choices":[{"delta":{"content":" world"}}]}\n\n`;
    const events = await collect(makeStream(text));
    expect(events).toHaveLength(2);
    expect(events[0]).toEqual({ delta: 'Hello' });
    expect(events[1]).toEqual({ delta: ' world' });
  });

  it('parses ark.session event', async () => {
    const text = `event: ark.session\ndata: {"session_id":"sess-123","thread":null}\n\n`;
    const events = await collect(makeStream(text));
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual({ type: 'ark.session', session_id: 'sess-123', thread: null });
  });

  it('keeps turn_id on ark.session and the terminal snapshot', async () => {
    const text = [
      'event: ark.session',
      'data: {"session_id":"sess-123","thread":null,"turn_id":"turn-abc"}',
      '',
      'event: ark.snapshot',
      'data: {"session_id":"sess-123","turn_id":"turn-abc","totals":{"input":10,"output":2},"commit":null,"files":0}',
      '',
    ].join('\n');
    const events = await collect(makeStream(text));
    expect(events[0]).toMatchObject({ type: 'ark.session', session_id: 'sess-123', turn_id: 'turn-abc' });
    expect(events[1]).toMatchObject({ type: 'ark.snapshot', turn_id: 'turn-abc' });
  });

  it('keeps turn_id on ark.error and ark.pending_action when the server sends it', async () => {
    const text = [
      'event: ark.error',
      'data: {"code":"budget","message":"spent","turn_id":"turn-abc"}',
      '',
      'event: ark.pending_action',
      'data: {"action_id":"a1","tool":"write","arguments":"{}","turn_id":"turn-abc"}',
      '',
    ].join('\n');
    const events = await collect(makeStream(text));
    expect(events[0]).toMatchObject({ type: 'ark.error', code: 'budget', turn_id: 'turn-abc' });
    expect(events[1]).toMatchObject({ type: 'ark.pending_action', action_id: 'a1', turn_id: 'turn-abc' });
  });

  it('parses ark.tool_call and ark.tool_result events', async () => {
    const text = [
      'event: ark.tool_call',
      'data: {"call_id":"c1","tool":"search","arguments":{"q":"test"}}',
      '',
      'event: ark.tool_result',
      'data: {"call_id":"c1","ok":true,"result":"Found 3 results"}',
      '',
    ].join('\n');
    const events = await collect(makeStream(text));
    expect(events).toHaveLength(2);
    expect(events[0]).toEqual({
      type: 'ark.tool_call',
      call_id: 'c1',
      tool: 'search',
      arguments: { q: 'test' },
    });
    expect(events[1]).toEqual({
      type: 'ark.tool_result',
      call_id: 'c1',
      ok: true,
      result: 'Found 3 results',
    });
  });

  it('parses ark.pending_action event', async () => {
    const text = `event: ark.pending_action\ndata: {"action_id":"a1","tool":"write","arguments":"{\\"path\\":\\"a.md\\"}"}\n\n`;
    const events = await collect(makeStream(text));
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual({
      type: 'ark.pending_action',
      action_id: 'a1',
      tool: 'write',
      arguments: '{"path":"a.md"}',
    });
  });

  it('parses ark.snapshot event', async () => {
    const text = `event: ark.snapshot\ndata: {"commit":"abc123","files":2}\n\n`;
    const events = await collect(makeStream(text));
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual({ type: 'ark.snapshot', commit: 'abc123', files: 2 });
  });

  it('parses ark.error event', async () => {
    const text = `event: ark.error\ndata: {"code":"budget","message":"Token budget exceeded"}\n\n`;
    const events = await collect(makeStream(text));
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual({
      type: 'ark.error',
      code: 'budget',
      message: 'Token budget exceeded',
    });
  });

  it('parses ark.references event', async () => {
    const text = [
      'event: ark.references',
      'data: {"references":[{"path":"notes/a.md","title":"A","section":"notes/a.md > ## 背景"},{"path":"notes/b.md"}]}',
      '',
    ].join('\n');
    const events = await collect(makeStream(text));
    expect(events).toEqual([
      {
        type: 'ark.references',
        references: [
          { path: 'notes/a.md', title: 'A', section: 'notes/a.md > ## 背景' },
          { path: 'notes/b.md' },
        ],
      },
    ]);
  });

  it('parses ark.plan event with the working plan steps', async () => {
    const text = [
      'event: ark.plan',
      'data: {"steps":[{"title":"读主线笔记","status":"in_progress","anchor":"note.md 第 1-3 行"},'
        + '{"title":"写综述","status":"pending"}]}',
      '',
    ].join('\n');
    const events = await collect(makeStream(text));
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual({
      type: 'ark.plan',
      steps: [
        { title: '读主线笔记', status: 'in_progress', anchor: 'note.md 第 1-3 行' },
        { title: '写综述', status: 'pending' },
      ],
    });
  });

  it('parses an ark.plan clear, where empty steps mean the plan was removed', async () => {
    const text = `event: ark.plan\ndata: {"steps":[]}\n\n`;
    const events = await collect(makeStream(text));
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual({ type: 'ark.plan', steps: [] });
  });

  it('parses ark.steer event with the interjection and its turn', async () => {
    const text = `event: ark.steer\ndata: {"message":"先别发，改走归档流程","turn_id":"t-1"}\n\n`;
    const events = await collect(makeStream(text));
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual({
      type: 'ark.steer',
      message: '先别发，改走归档流程',
      turn_id: 't-1',
    });
  });

  it('parses ark.failover in the shape the failover chain actually records', async () => {
    // failed_model/category/detail/at on the wire, next_model optional — the backend test
    // `test_failover_serve.py` pins this same shape.
    const text = [
      'event: ark.failover',
      'data: {"failed_model":"openai/fake-chat","category":"upstream","detail":"503 upstream","next_model":"openai/fake-backup","at":"2026-11-29T00:00:00Z"}',
      '',
      'event: ark.failover',
      'data: {"failed_model":"openai/fake-chat","category":"empty","detail":"流结束但没有输出","at":"2026-11-29T00:00:01Z"}',
      '',
    ].join('\n');
    const events = await collect(makeStream(text));
    expect(events).toHaveLength(2);
    expect(events[0]).toEqual({
      type: 'ark.failover',
      failed_model: 'openai/fake-chat',
      category: 'upstream',
      detail: '503 upstream',
      next_model: 'openai/fake-backup',
      at: '2026-11-29T00:00:00Z',
    });
    expect(events[1]).toEqual({
      type: 'ark.failover',
      failed_model: 'openai/fake-chat',
      category: 'empty',
      detail: '流结束但没有输出',
      at: '2026-11-29T00:00:01Z',
    });
  });

  it('handles cross-chunk line splits', async () => {
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('data: {"choices":[{"delta":'));
        controller.enqueue(new TextEncoder().encode('{"content":"test"}}]}\n\n'));
        controller.close();
      },
    });
    const events = await collect(stream);
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual({ delta: 'test' });
  });

  it('ignores [DONE] marker', async () => {
    const text = `data: {"choices":[{"delta":{"content":"done"}}]}\n\ndata: [DONE]\n\n`;
    const events = await collect(makeStream(text));
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual({ delta: 'done' });
  });
});

describe('sendChatRequest', () => {
  it('sends POST request with correct headers and body', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      body: new ReadableStream(),
    });

    const request = {
      model: 'deepseek-flash',
      messages: [{ role: 'user' as const, content: 'test' }],
      stream: true as const,
    };

    await sendChatRequest('http://localhost:8650', 'token123', request);

    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8650/v1/chat/completions',
      expect.objectContaining({
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: 'Bearer token123',
        },
        body: JSON.stringify(request),
      })
    );
  });

  it('throws on non-ok response', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 500,
      text: async () => 'Internal error',
    });

    await expect(
      sendChatRequest('http://localhost:8650', 'token', { model: 'deepseek-flash', messages: [], stream: true }),
    ).rejects.toThrow('500: Internal error');
  });

  it('carries the workbench focus (attachments) in the ark extension', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      body: new ReadableStream(),
    });

    const request = {
      model: 'deepseek-flash',
      messages: [{ role: 'user' as const, content: 'test' }],
      stream: true as const,
      ark: {
        session_id: 's1',
        workbench: {
          attachments: [{ kind: 'collect', id: 'c-1', path: '收件箱/采集/a.md', title: '条目', snippet: '摘录' }],
        },
      },
    };

    await sendChatRequest('http://localhost:8650', 'token123', request);

    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8650/v1/chat/completions',
      expect.objectContaining({ body: JSON.stringify(request) })
    );
  });

  it('explains a missing chat model instead of showing the JSON detail', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 404,
      text: async () => '{"detail":"No chat model configured"}',
    });

    await expect(
      sendChatRequest('http://localhost:8650', 'token', { model: 'deepseek-flash', messages: [], stream: true }),
    ).rejects.toThrow('未配置对话模型');
  });
});

describe('fetchModelTiers', () => {
  it('parses the tiers out of a /v1/models response', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        object: 'list',
        data: [{ id: 'fake-chat' }],
        tiers: ['auto', 'chat', 'fast', 'deep'],
      }),
    });

    const tiers = await fetchModelTiers('http://localhost:8650', 'token');

    expect(tiers).toEqual(['auto', 'chat', 'fast', 'deep']);
  });

  it('degrades to the default pair on any failure, never blocking the chat', async () => {
    global.fetch = vi.fn().mockRejectedValue(new Error('down'));

    expect(await fetchModelTiers('http://localhost:8650', 'token')).toEqual(['auto', 'chat']);

    global.fetch = vi.fn().mockResolvedValue({ ok: false, status: 404 });

    expect(await fetchModelTiers('http://localhost:8650', 'token')).toEqual(['auto', 'chat']);
  });
});

describe('chatFailureMessage', () => {
  it('maps a missing chat model to what to fix', () => {
    expect(chatFailureMessage(404, '{"detail":"No chat model configured"}')).toContain('未配置对话模型');
  });

  it('maps a missing agent budget', () => {
    expect(chatFailureMessage(403, '{"detail":"No agent budget configured"}')).toContain('[budget.agent]');
  });

  it('maps a rejected token', () => {
    expect(chatFailureMessage(401, 'nope')).toContain('ARK_TOKEN');
  });

  it('keeps anything else intact for reporting', () => {
    expect(chatFailureMessage(500, 'boom')).toBe('500: boom');
  });
});

describe('sendActionDecision', () => {
  it('sends approve decision', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      body: new ReadableStream(),
    });

    await sendActionDecision('http://localhost:8650', 'token', 'action-1', 'approve');

    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8650/v1/actions/action-1',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ decision: 'approve' }),
      })
    );
  });

  it('carries the note with the decision when one was typed', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: true, body: new ReadableStream() });

    await sendActionDecision('http://localhost:8650', 'token', 'a1', 'reject', '收件人错了');

    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8650/v1/actions/a1',
      expect.objectContaining({
        body: JSON.stringify({ decision: 'reject', reason: '收件人错了' }),
      })
    );
  });

  it('omits the note field entirely when none was typed', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: true, body: new ReadableStream() });

    await sendActionDecision('http://localhost:8650', 'token', 'a1', 'approve', undefined);

    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8650/v1/actions/a1',
      expect.objectContaining({
        body: JSON.stringify({ decision: 'approve' }),
      })
    );
  });

  it('throws on 409 expired action', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      text: async () => 'Action expired',
    });

    await expect(sendActionDecision('http://localhost:8650', 'token', 'a1', 'approve')).rejects.toThrow('409: Action expired');
  });
});

describe('sendSteer', () => {
  it('posts the interjection to the session and reports the queue position', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ session_id: 's1', status: 'queued', position: 1 }),
    });

    const result = await sendSteer('http://localhost:8650', 'token', 's1', '先别发，改走归档流程');

    expect(result).toEqual({ session_id: 's1', status: 'queued', position: 1 });
    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8650/v1/sessions/s1/steer',
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({ Authorization: 'Bearer token' }),
        body: JSON.stringify({ message: '先别发，改走归档流程' }),
      })
    );
  });

  it('throws with the status when there is no active turn', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      text: async () => '{"detail":"no active turn in this session"}',
    });

    await expect(sendSteer('http://localhost:8650', 'token', 's1', 'hello'))
      .rejects.toThrow('409');
  });
});

describe('endSession', () => {
  it('returns checkpoint status', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'saved', excerpt: 'Test conversation' }),
    });

    const result = await endSession('http://localhost:8650', 'token', 'sess-1');
    expect(result).toEqual({ status: 'saved', excerpt: 'Test conversation' });
  });
});

describe('sendTurnFeedback', () => {
  /** A full record: every field the panel reads is in the fixture. */
  const record = {
    turn_id: 'turn-abc',
    rating: 'down',
    category: '事实错误',
    reason: '引用了不存在的笔记',
    session_id: 'sess-1',
    recorded_at: '2026-11-28T00:00:00+00:00',
    trace_path: '.ark/traces/2026-11-28/turn-abc.json',
  };

  it('posts the rating to the turn feedback endpoint', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => record });

    const result = await sendTurnFeedback('http://localhost:8650', 'token', 'turn-abc', {
      rating: 'down',
      category: '事实错误',
      reason: '引用了不存在的笔记',
      session_id: 'sess-1',
    });

    expect(result).toEqual(record);
    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8650/v1/turns/turn-abc/feedback',
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({ Authorization: 'Bearer token' }),
        body: JSON.stringify({
          rating: 'down',
          category: '事实错误',
          reason: '引用了不存在的笔记',
          session_id: 'sess-1',
        }),
      })
    );
  });

  it('passes a server refusal on to the caller', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: false, status: 422, text: async () => 'bad rating' });

    await expect(
      sendTurnFeedback('http://localhost:8650', 'token', 'turn-abc', { rating: 'down' })
    ).rejects.toThrow('422: bad rating');
  });
});

describe('listTurnFeedback', () => {
  const record = {
    turn_id: 'turn-abc',
    rating: 'down',
    category: null,
    reason: null,
    session_id: null,
    recorded_at: '2026-11-28T00:00:00+00:00',
    trace_path: null,
  };

  it('gets recent records with the filters in the query string', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ data: [record] }) });

    const rows = await listTurnFeedback('http://localhost:8650', 'token', { limit: 5, rating: 'down' });

    expect(rows).toEqual([record]);
    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8650/v1/turns/feedback?limit=5&rating=down',
      expect.objectContaining({ headers: expect.objectContaining({ Authorization: 'Bearer token' }) })
    );
  });

  it('requests without a query string when no filter is given', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ data: [] }) });

    await listTurnFeedback('http://localhost:8650', 'token');

    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8650/v1/turns/feedback',
      expect.anything()
    );
  });

  it('returns an empty list when the server sends no data key', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });

    await expect(listTurnFeedback('http://localhost:8650', 'token')).resolves.toEqual([]);
  });
});

describe('probeConnection', () => {
  it('reports ok when the server answers the model list', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ data: [] }) });

    await expect(probeConnection('http://localhost:8650', 'token')).resolves.toBe('ok');
    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8650/v1/models',
      expect.objectContaining({ headers: expect.objectContaining({ Authorization: 'Bearer token' }) })
    );
  });

  it('tells a rejected token apart from a server that is not there', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: false, status: 401, text: async () => '' });
    await expect(probeConnection('http://localhost:8650', 'bad')).resolves.toBe('unauthorized');

    global.fetch = vi.fn().mockRejectedValue(new TypeError('fetch failed'));
    await expect(probeConnection('http://localhost:8650', 'token')).resolves.toBe('unreachable');
  });

  it('trims trailing slashes off the address', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: true, status: 200 });

    await probeConnection('http://host:1///', 'token');
    expect(fetch).toHaveBeenCalledWith('http://host:1/v1/models', expect.anything());
  });
});

describe('endSession', () => {
  it('treats a session the server never opened as already finished', async () => {
    // Opening a conversation from the list does not create it in the server's memory, so a plain
    // "new conversation" used to end with a 404 and a 「结束会话失败」 notice.
    global.fetch = vi.fn().mockResolvedValue({ ok: false, status: 404, text: async () => 'nope' });

    await expect(endSession('http://localhost:8650', 'token', 'gone')).resolves.toEqual({
      status: 'skipped',
      reason: 'session not found',
    });
  });

  it('passes a real failure on to the caller', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: false, status: 500, text: async () => 'boom' });

    await expect(endSession('http://localhost:8650', 'token', 's1')).rejects.toThrow('500: boom');
  });

  it('returns what the server said when it worked', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ status: 'saved', excerpt: '好的' }),
    });

    await expect(endSession('http://localhost:8650', 'token', 's1')).resolves.toEqual({
      status: 'saved',
      excerpt: '好的',
    });
  });
});
