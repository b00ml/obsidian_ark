import { mkdtempSync, mkdirSync, writeFileSync, existsSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { isServeRunning, readLogTail, stopNotRunningCopy, stopServe } from '../serverControl';
import { Notice } from './fixtures/obsidian';

/**
 * `stopServe` is the dangerous half of the lifecycle: it runs `taskkill /T /F`. These tests pin
 * down that it refuses anything it cannot prove is this vault's `ark serve`, because a stale
 * pidfile can name a pid the OS has since handed to an unrelated process.
 */
describe('stopServe identity checks', () => {
  let vault: string;
  let arkDir: string;

  beforeEach(() => {
    vault = mkdtempSync(join(tmpdir(), 'ark-vault-'));
    arkDir = join(vault, '.ark');
    mkdirSync(arkDir, { recursive: true });
  });

  afterEach(() => {
    rmSync(vault, { recursive: true, force: true });
  });

  const writePid = (pid: number) => writeFileSync(join(arkDir, 'serve.pid'), String(pid), 'utf-8');
  const writeIdentity = (pid: number) =>
    writeFileSync(
      join(arkDir, 'serve.identity.json'),
      JSON.stringify({ pid, exe: process.execPath, vaultPath: vault, port: 8650, startedAt: '', adopted: false }),
      'utf-8',
    );

  it('reports not-running when no pidfile exists', async () => {
    expect(await stopServe(vault)).toEqual({ status: 'not-running' });
  });

  it('drops a stale pidfile without killing anything', async () => {
    // 999999 is above the pid range on every supported platform, so it cannot resolve.
    writePid(999999);
    writeIdentity(999999);
    expect(await stopServe(vault)).toEqual({ status: 'not-running' });
    expect(existsSync(join(arkDir, 'serve.pid'))).toBe(false);
    expect(existsSync(join(arkDir, 'serve.identity.json'))).toBe(false);
  });

  it('refuses a live pid with no identity record', async () => {
    writePid(process.pid); // this test process: definitely alive, definitely not ark serve
    const outcome = await stopServe(vault);
    expect(outcome.status).toBe('refused');
    if (outcome.status === 'refused') {
      expect(outcome.reason).toBe('identity-unverified');
      expect(outcome.detail).toContain(String(process.pid));
    }
    // Nothing may be deleted when the stop is refused: the record is the only clue left.
    expect(existsSync(join(arkDir, 'serve.pid'))).toBe(true);
  });

  it('refuses a live pid whose command line is not ark serve', async () => {
    writePid(process.pid);
    writeIdentity(process.pid);
    const outcome = await stopServe(vault);
    expect(outcome.status).toBe('refused');
    if (outcome.status === 'refused') expect(outcome.reason).toBe('identity-mismatch');
    expect(existsSync(join(arkDir, 'serve.pid'))).toBe(true);
  });

  it('ignores a stale core.lock without deleting it', async () => {
    writeFileSync(join(arkDir, 'core.lock'), JSON.stringify({ pid: 999999, port: 8650 }), 'utf-8');
    expect(await stopServe(vault)).toEqual({ status: 'not-running' });
    expect(existsSync(join(arkDir, 'core.lock'))).toBe(true);
  });

  it('refuses a live core.lock pid whose command line is not ark serve', async () => {
    writeFileSync(join(arkDir, 'core.lock'), JSON.stringify({ pid: process.pid, port: 8650 }), 'utf-8');
    const outcome = await stopServe(vault);
    expect(outcome.status).toBe('refused');
    if (outcome.status === 'refused') expect(outcome.reason).toBe('identity-mismatch');
    expect(existsSync(join(arkDir, 'core.lock'))).toBe(true);
  });
});

describe('isServeRunning', () => {
  it('is false for a vault with no records', () => {
    const vault = mkdtempSync(join(tmpdir(), 'ark-vault-'));
    try {
      expect(isServeRunning(vault)).toBe(false);
    } finally {
      rmSync(vault, { recursive: true, force: true });
    }
  });

  it('cleans up a pidfile whose process is gone', () => {
    const vault = mkdtempSync(join(tmpdir(), 'ark-vault-'));
    try {
      mkdirSync(join(vault, '.ark'), { recursive: true });
      const pidfile = join(vault, '.ark', 'serve.pid');
      writeFileSync(pidfile, '999999', 'utf-8');
      expect(isServeRunning(vault)).toBe(false);
      expect(existsSync(pidfile)).toBe(false);
    } finally {
      rmSync(vault, { recursive: true, force: true });
    }
  });
});

describe('readLogTail', () => {
  it('returns the last non-blank lines', () => {
    const vault = mkdtempSync(join(tmpdir(), 'ark-vault-'));
    try {
      mkdirSync(join(vault, '.ark'), { recursive: true });
      writeFileSync(join(vault, '.ark', 'serve.log'), 'a\nb\n\nc\n', 'utf-8');
      expect(readLogTail(vault, 2)).toBe('b\nc');
    } finally {
      rmSync(vault, { recursive: true, force: true });
    }
  });

  it('returns an empty string when there is no log', () => {
    const vault = mkdtempSync(join(tmpdir(), 'ark-vault-'));
    try {
      expect(readLogTail(vault)).toBe('');
    } finally {
      rmSync(vault, { recursive: true, force: true });
    }
  });
});

describe('serialized lifecycle', () => {
  it('runs queued tasks one at a time, even after one rejects', async () => {
    const { enqueueServeLifecycle } = await import('../serverControl');
    const order: string[] = [];
    const slow = enqueueServeLifecycle(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
      order.push('first');
      throw new Error('boom');
    });
    const next = enqueueServeLifecycle(async () => {
      order.push('second');
      return 'ok';
    });

    await expect(slow).rejects.toThrow('boom');
    expect(await next).toBe('ok');
    expect(order).toEqual(['first', 'second']);
  });
});

describe('startServe adopt path', () => {
  it('raises a notice that the running instance was taken over, not replaced', async () => {
    const vault = mkdtempSync(join(tmpdir(), 'ark-vault-'));
    try {
      writeFileSync(join(vault, '.env'), 'ARK_TOKEN=test-token\n', 'utf-8');
      // A healthy serve answers /v1/models; the port is otherwise unused, so nothing else
      // in the adopt path has to run.
      const realFetch = globalThis.fetch;
      globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch;
      try {
        const { startServe } = await import('../serverControl');
        const outcome = await startServe({
          projectDir: '',
          python: '',
          vaultPath: vault,
          token: '',
          serverUrl: 'http://127.0.0.1:8799',
        });
        expect(outcome.status).toBe('already-running');
        expect(Notice.shown.some((message) => message.includes('未替换'))).toBe(true);
      } finally {
        globalThis.fetch = realFetch;
      }
    } finally {
      rmSync(vault, { recursive: true, force: true });
    }
  });
});

describe('stopNotRunningCopy', () => {
  it('distinguishes an unmanaged live service from a truly stopped one', () => {
    expect(stopNotRunningCopy(true)).toContain('不归本面板管理');
    expect(stopNotRunningCopy(true)).toContain('部署脚本');
    expect(stopNotRunningCopy(false)).toBe('ark serve 未在运行。');
  });
});
