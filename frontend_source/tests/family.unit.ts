import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { formOf, lookalikes, NEW_PERSON, type FamilyContact } from '../src/lib/family.ts';
import { LINE_BOT_LINK, LINE_BOT_QR } from '../src/lib/line-bot.ts';

test('a code says which of its characters look alike, each once, and nothing when there are none', () => {
  assert.deepEqual(lookalikes('K0O7I1Q0'), ['zero', 'letterO', 'one', 'letterI']);
  assert.deepEqual(lookalikes('AB2CDE34'), []);
});

test('an edit sends what the person has, and a new person gets no weekly summary and no chat summaries', () => {
  const { name, relationship, notify_missed, notify_taken, notify_emotion, notify_weekly, share_summary } = NEW_PERSON;
  assert.deepEqual([name, relationship, notify_missed, notify_taken, notify_emotion, notify_weekly, share_summary],
    ['', 'family', true, true, true, false, false]);
  const contact = { ...NEW_PERSON, id: 4, name: '王志明', relationship: '', line_id: null, verified: false, notify_weekly: true } as FamilyContact;
  assert.deepEqual(formOf(contact), { ...NEW_PERSON, name: '王志明', notify_weekly: true });
});

test('the LINE account has one owner, and the link and the QR picture are the same account', () => {
  const account = /-(\w+)\.png$/.exec(LINE_BOT_QR)?.[1];
  assert.equal(LINE_BOT_LINK, `https://line.me/R/ti/p/%40${account}`);
  assert.ok(existsSync(fileURLToPath(new URL(`../public${LINE_BOT_QR}`, import.meta.url))));
  const src = fileURLToPath(new URL('../src', import.meta.url));
  for (const path of readdirSync(src, { recursive: true, encoding: 'utf8' }).filter(name => /\.tsx?$/.test(name) && !name.endsWith('line-bot.ts'))) {
    assert.doesNotMatch(readFileSync(`${src}/${path}`, 'utf8'), new RegExp(`${account}|line\\.me/`), path);
  }
});
