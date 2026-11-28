import { describe, expect, it } from 'vitest';
import { createGenerationGuard } from '../splitDiff/generationGuard';

/** Deferred promise: tests decide exactly when (and in which order) tasks settle. */
function defer<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('createGenerationGuard', () => {
  it('delivers the first run and exposes its generation', async () => {
    const guard = createGenerationGuard();
    const task = guard.run(async (gen) => `g${gen}`);
    expect(guard.current()).toBe(1);
    await expect(task).resolves.toBe('g1');
    expect(guard.isCurrent(1)).toBe(true);
  });

  it('discards a stale response that resolves after a newer run', async () => {
    const guard = createGenerationGuard();
    const slow = defer<string>();
    const fast = defer<string>();

    // Two runs launched in order; the first resolves LAST.
    const stale = guard.run(() => slow.promise);
    const fresh = guard.run(() => fast.promise);
    fast.resolve('新的结果');
    slow.resolve('旧的结果');

    // The late older response is silently dropped — never delivered, never thrown.
    await expect(stale).resolves.toBeNull();
    await expect(fresh).resolves.toBe('新的结果');
    expect(guard.isCurrent(1)).toBe(false);
    expect(guard.isCurrent(2)).toBe(true);
  });

  it('discards errors from superseded runs instead of surfacing them', async () => {
    const guard = createGenerationGuard();
    const stale = defer<string>();
    const task = guard.run(() => stale.promise);
    guard.next(); // a newer request starts; the old one is now obsolete
    stale.reject(new Error('network died'));
    await expect(task).resolves.toBeNull();
  });

  it('still rethrows errors from the newest run', async () => {
    const guard = createGenerationGuard();
    const task = guard.run(async () => {
      throw new Error('still live');
    });
    await expect(task).rejects.toThrow('still live');
  });

  it('next() invalidates in-flight runs without launching a task', async () => {
    const guard = createGenerationGuard();
    const gate = defer<string>();
    const task = guard.run(() => gate.promise);
    guard.next();
    gate.resolve('太晚了');
    await expect(task).resolves.toBeNull();
    expect(guard.current()).toBe(2);
  });
});
