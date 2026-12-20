// A request to the server has an end (lib/api-deadline.ts). No browser needed:
//   node --experimental-strip-types --test tests/api-deadline.unit.ts
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { fetchWithin } from '../src/lib/api-deadline.ts';

const real = globalThis.fetch;
afterEach(() => { globalThis.fetch = real; });
/** Ends only when it is told to, as a real request does. */
const hangs = (signal?: AbortSignal | null) => new Promise<never>((_, reject) => {
  signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
});

test('an answer is given whole, a refusal with its reason', async () => {
  globalThis.fetch = async (url, init) => new Response(JSON.stringify({ url, method: init?.method }), { status: 200 });
  assert.deepEqual(await fetchWithin('/api/x', { method: 'POST' }), { ok: true, status: 200, body: { url: '/api/x', method: 'POST' }, unknown: false, late: false });
  globalThis.fetch = async () => new Response(JSON.stringify({ detail: 'same_bag' }), { status: 409 });
  assert.deepEqual(await fetchWithin('/api/x'), { ok: false, status: 409, body: { detail: 'same_bag' }, unknown: false, late: false });
});

test('an answer without JSON has no body, and a 5xx says nothing about what was done', async () => {
  globalThis.fetch = async () => new Response(null, { status: 204 });
  assert.deepEqual(await fetchWithin('/api/x'), { ok: true, status: 204, body: null, unknown: false, late: false });
  globalThis.fetch = async () => new Response('<html>Bad gateway</html>', { status: 502 });
  assert.deepEqual(await fetchWithin('/api/x'), { ok: false, status: 502, body: null, unknown: true, late: false });
  globalThis.fetch = async () => new Response(null, { status: 408 });      // the request did not arrive whole
  assert.deepEqual(await fetchWithin('/api/x'), { ok: false, status: 408, body: null, unknown: true, late: false });
});

const NONE = { ok: false, status: null, body: null, unknown: true, late: true };
test('no answer, a body that never ends and a lost connection all end in "nobody knows"', async () => {
  globalThis.fetch = (_, init) => hangs(init?.signal);
  assert.deepEqual(await fetchWithin('/api/x', {}, 20), NONE);
  globalThis.fetch = async (_, init) => ({ ok: true, status: 200, text: () => hangs(init?.signal) }) as unknown as Response;
  assert.deepEqual(await fetchWithin('/api/x', {}, 20), NONE);
  globalThis.fetch = async () => { throw new TypeError('Failed to fetch'); };
  assert.deepEqual(await fetchWithin('/api/x'), { ...NONE, late: false });   // known at once
});
