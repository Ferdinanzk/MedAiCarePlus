import assert from 'node:assert/strict';
import { test } from 'node:test';
import { getFaceSession } from '../src/lib/face-auth.ts';

test('corrupt saved login is cleared and enrollment can use its fallback name', (t) => {
  const values = new Map<string, string>([['face_auth_user', '{broken']]);
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous);
    else Reflect.deleteProperty(globalThis, 'localStorage');
  });
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
    getItem: (key: string) => values.get(key) ?? null,
    removeItem: (key: string) => { values.delete(key); },
  } });
  assert.equal(getFaceSession()?.name || 'user', 'user');
  assert.equal(values.has('face_auth_user'), false);
  assert.equal(getFaceSession(), null);
  values.set('face_auth_user', 'null');
  assert.equal(getFaceSession()?.name || 'user', 'user');
  values.set('face_auth_user', JSON.stringify({ name: 'Test Patient', loginAt: '2026-12-12' }));
  assert.equal(getFaceSession()?.name, 'Test Patient');
});
