import { describe, expect, it } from 'vitest';

/**
 * Guardrail for the jsdom blind spot: Chromium's `fetch` throws `TypeError: Failed to
 * execute 'fetch' on 'Window': Illegal invocation` when called with a foreign receiver,
 * but Node's fetch (undici) accepts any receiver. A receiver bug — pulling `fetch` off
 * an object and calling it detached — used to pass here and fail only in the real
 * Obsidian window. The vitest setup installs a Chromium-contract stand-in; these tests
 * pin its contract.
 */
describe('fetch contract (Chromium receiver rules)', () => {
  it('throws the Chromium TypeError when fetch is called on a foreign receiver', () => {
    const detached = globalThis.fetch;
    expect(() => detached.call({}, 'data:text/plain,ok')).toThrow(TypeError);
    expect(() => detached.call({}, 'data:text/plain,ok')).toThrow(
      "Failed to execute 'fetch' on 'Window': Illegal invocation",
    );
  });

  it('lets plain calls through and delegates to the original fetch', async () => {
    const response = await fetch('data:text/plain,ok');
    expect(response.status).toBe(200);
    expect(await response.text()).toBe('ok');
  });

  it('lets globalThis, undefined and null receivers through', async () => {
    await expect(fetch.call(globalThis, 'data:text/plain,ok')).resolves.toBeTruthy();
    await expect(fetch.call(undefined, 'data:text/plain,ok')).resolves.toBeTruthy();
    await expect(fetch.call(null, 'data:text/plain,ok')).resolves.toBeTruthy();
  });
});
