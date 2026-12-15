import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { rolldown } from 'rolldown';

test('family code requests use the configured API and auth owner; failures remain recoverable', async (t) => {
  // Compile the real API modules with the same define replacement Vite uses; no server or network is needed.
  const bundle = await rolldown({
    input: fileURLToPath(new URL('../src/lib/notify-api.ts', import.meta.url)),
    transform: { define: { 'import.meta.env.VITE_AI_API_URL': JSON.stringify('https://api.example.invalid') } },
  });
  const { output } = await bundle.generate({ format: 'es' });
  await bundle.close();
  const chunk = output.find(item => item.type === 'chunk');
  assert.ok(chunk);
  const { notifyApi } = await import(`data:text/javascript;base64,${Buffer.from(chunk.code).toString('base64')}`);
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous);
    else Reflect.deleteProperty(globalThis, 'localStorage');
  });
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true, value: { getItem: () => 'test-token' },
  });
  let reply: Response | Error = new Response(JSON.stringify({ code: '123456' }));
  const requests: { url: string; options: RequestInit }[] = [];
  t.mock.method(globalThis, 'fetch', async (url: string, options: RequestInit) => {
    requests.push({ url, options });
    if (reply instanceof Error) throw reply;
    return reply;
  });
  assert.deepEqual(await notifyApi.generateCode(42), { code: '123456' });
  assert.equal(requests[0].url, 'https://api.example.invalid/api/notify/generate-code');
  assert.equal(requests[0].options.method, 'POST');
  assert.deepEqual(JSON.parse(requests[0].options.body as string), { contact_id: 42 });
  assert.deepEqual(requests[0].options.headers, { Authorization: 'Bearer test-token', 'Content-Type': 'application/json' });
  reply = new Response(JSON.stringify({ detail: 'contact_not_found' }), { status: 404 });
  assert.deepEqual(await notifyApi.generateCode(42), { error: 'contact_not_found' });
  reply = new Response('unavailable', { status: 503 });
  assert.deepEqual(await notifyApi.generateCode(42), { error: 'HTTP 503' });
  reply = new Error('offline');
  await assert.rejects(notifyApi.generateCode(42), /offline/);
});
