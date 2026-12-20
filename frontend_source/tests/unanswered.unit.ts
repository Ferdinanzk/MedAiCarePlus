// A save that nobody answered (lib/unanswered.ts): when it is settled, and which id it has. No browser needed:
//   node --experimental-strip-types --test tests/unanswered.unit.ts
import assert from 'node:assert/strict';
import { afterEach, beforeEach, test } from 'node:test';
import { saveOf, send, setAside, unanswered, whyWaiting } from '../src/lib/unanswered.ts';

const real = globalThis.fetch;
let signedIn: number | null = 7;
let asked: { url: string; method?: string; body: Record<string, unknown> }[] = [];
/** What the server says, one answer after the other: a status, or null for none at all. */
let says: (number | null)[] = [];

beforeEach(() => {
  signedIn = 7;
  asked = [];
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
    getItem: (key: string) => (signedIn === null ? null : key === 'face_auth_user' ? JSON.stringify({ name: 'Test', u_id: signedIn }) : `token-${signedIn}`),
  } });
  globalThis.fetch = async (url, init) => {
    asked.push({ url: String(url), method: init?.method, body: JSON.parse(String(init?.body)) });
    const status = says.shift();
    if (status === null || status === undefined) throw new TypeError('connection lost');
    return new Response(JSON.stringify({ id: 1 }), { status });
  };
});
afterEach(() => { globalThis.fetch = real; Reflect.deleteProperty(globalThis, 'localStorage'); });

let windows = 0;
let ids = 0;
const nextRefill = () => `refill ${++windows}`;
/** A refill in its window, each time it is opened with an id of its own. */
const refill = (quantity: number, about = nextRefill()) => saveOf({
  about, url: `/api/medications/${about.slice(7)}/supply`, body: { quantity }, values: { quantity: String(quantity) }, id: `id-${++ids}`,
});

test('a first refusal settles it: the server did nothing', async () => {
  for (const status of [400, 401, 403, 404, 409, 422, 429]) {
    says = [status];
    const about = nextRefill();
    assert.equal((await send(refill(28, about))).state, 'refused', String(status));
    assert.equal(unanswered(about), undefined);
  }
});

test('no answer, a 408 and a 5xx keep it, for the window that is opened again', async () => {
  for (const status of [null, 408, 500, 502, 503, 524]) {
    says = [status];
    const about = nextRefill();
    const save = refill(28, about);
    assert.equal((await send(save)).state, 'unanswered', String(status));
    assert.equal(unanswered(about), save);
    assert.deepEqual(unanswered<{ quantity: string }>(about)!.values, { quantity: '28' });
  }
});

test('once it is unanswered only a word about what was sent settles it, not one about the person or the moment', async () => {
  for (const status of [401, 403, 408, 429, 500, 503, null]) {
    says = [null, status, 200];
    const about = nextRefill();
    const save = refill(28, about);
    await send(save);
    assert.equal((await send(save)).state, 'unanswered', String(status));
    assert.equal(unanswered(about), save);
    assert.equal((await send(save)).state, 'stored');
    assert.equal(unanswered(about), undefined);
  }
  for (const status of [400, 404, 409, 422]) {
    says = [null, status];
    const about = nextRefill();
    const save = refill(28, about);
    await send(save);
    assert.equal((await send(save)).state, 'refused', String(status));
    assert.equal(unanswered(about), undefined);
  }
});

test('a 200 that is not the server\'s own answer settles nothing: the login page of a Wi-Fi', async () => {
  globalThis.fetch = async () => new Response('<html>Welcome</html>', { status: 200 });
  assert.equal((await send(refill(28))).state, 'unanswered');
});

test('it is kept from the moment it is sent: the page can be left before the answer', async () => {
  let answer: (response: Response) => void = () => {};
  globalThis.fetch = () => new Promise((resolve) => { answer = resolve; });
  const about = nextRefill();
  const save = refill(28, about);
  const first = send(save);
  assert.equal(unanswered(about), save);
  answer(new Response('{"id":1}', { status: 200 }));
  assert.equal((await first).state, 'stored');
  assert.equal(unanswered(about), undefined);
});

test('set aside, its window is empty again; the same values keep their id, others get their own', async () => {
  says = [null, null, 200, 200];
  const about = nextRefill();
  const first = refill(28, about);
  await send(first);
  setAside(first);
  assert.equal(unanswered(about), undefined);
  const other = refill(30, about);
  assert.notEqual(other.id, first.id);
  await send(other);                                                 // no answer either
  assert.equal(unanswered(about), other);
  setAside(other);
  const again = refill(28, about);
  assert.equal(again.id, first.id);
  await send(again);
  assert.deepEqual(asked.map(({ body }) => body.request_id), [first.id, other.id, first.id]);
  assert.equal(refill(30, about).id, other.id);                      // still nobody knows about this one
  assert.notEqual(refill(28, about).id, first.id);                   // stored: the next 28 is another bag
});

test('it belongs to the person who sent it', async () => {
  says = [null];
  const about = nextRefill();
  const save = refill(28, about);
  await send(save);
  signedIn = 8;
  assert.equal(unanswered(about), undefined);
  assert.notEqual(refill(28, about).id, save.id);
  const answer = await send(save);                                   // its window is still open, another person signed in
  assert.deepEqual([answer.state, answer.status, asked.length], ['unanswered', 401, 1]);
  signedIn = 7;
  assert.equal(unanswered(about), save);
});

test('an edit adds nothing: it has no id and is not kept', async () => {
  says = [null];
  const save = saveOf({ about: null, url: '/api/medications/1', body: { name: 'ZINC' }, values: null, id: 'id-edit' });
  assert.equal((await send(save)).state, 'unanswered');
  assert.deepEqual(asked, [{ url: '/api/medications/1', method: 'PATCH', body: { name: 'ZINC' } }]);
});

test('what a locked window says', () => {
  assert.equal(whyWaiting(401), 'medications.unansweredSignedOut');
  assert.equal(whyWaiting(403), 'medications.unansweredTerms');
  for (const status of [null, 408, 429, 500, 503]) assert.equal(whyWaiting(status), 'medications.unanswered');
});
