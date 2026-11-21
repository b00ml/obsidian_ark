/**
 * Chromium-contract stand-in for `fetch`, installed for every test file.
 *
 * In the real Obsidian window (Chromium), `fetch` lives on `Window.prototype` and throws
 * `TypeError: Failed to execute 'fetch' on 'Window': Illegal invocation` when called with
 * a foreign receiver. Node's fetch (undici) accepts any receiver, so code that pulls
 * `fetch` off an object and calls it detached passes every jsdom test here and breaks
 * only in production. This wrapper reproduces Chromium's receiver rule so that class of
 * bug fails deterministically at test time instead: receivers `globalThis`, `undefined`
 * and `null` are let through and delegated to the original fetch, anything else throws.
 */
const originalFetch = globalThis.fetch;

function contractFetch(this: unknown, input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  if (this === undefined || this === null || this === globalThis) {
    return originalFetch.call(globalThis, input, init);
  }
  throw new TypeError("Failed to execute 'fetch' on 'Window': Illegal invocation");
}

globalThis.fetch = contractFetch as typeof fetch;
