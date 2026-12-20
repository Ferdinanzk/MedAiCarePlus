import assert from 'node:assert/strict';
import { test } from 'node:test';
import { countPresses, windowAfter } from '../src/components/ui/useQuestion.ts';

// The presses on "yes" of a ConfirmWindow (components/ui/useQuestion.ts): after 10 seconds without an answer it can be
// pressed again, so answers can come in any order, and for a thing that is no longer asked about.

test('one press: what its answer says', () => {
  const press = countPresses();
  assert.equal(press('chat 1')(true), 'done');
  assert.equal(press('chat 1')(false), 'failed');
});

test('pressed again: only the newest press may say that it failed', () => {
  const press = countPresses();
  const first = press('chat 1'), second = press('chat 1');
  assert.equal(first(false), 'overtaken');   // the second one may still work
  assert.equal(second(false), 'failed');
});

test('an older press that worked still counts as done, and nothing can fail after it', () => {
  const press = countPresses();
  const first = press('chat 1'), second = press('chat 1');
  assert.equal(first(true), 'done');
  assert.equal(second(false), 'overtaken');
  const failedFirst = countPresses();
  const older = failedFirst('chat 1'), newer = failedFirst('chat 1');
  assert.equal(newer(false), 'failed');
  assert.equal(older(true), 'done');   // after all
});

test('a thing that is asked about again later starts afresh, and things never speak for each other', () => {
  const press = countPresses();
  press('stop 4')(true);
  const again = press('stop 4'), other = press('stop 5');
  assert.equal(other(false), 'failed');
  assert.equal(again(false), 'failed');
});

test('a success settles the question that is open for the same thing, also when it was closed and opened again since', () => {
  // Delete, no answer, close, open the same question again, press again; then the first press works and the second fails
  const press = countPresses();
  const first = press('note 1'), visit = { thing: 'note 1' };
  const again = { thing: 'note 1' }, second = press('note 1');
  assert.equal(windowAfter(first(true), visit, again), 'leave');
  assert.equal(windowAfter(second(false), again, null), null);
});

test('a failure is said only in the window it was pressed in, and nothing is done to the window of another thing', () => {
  const mine = { thing: 'note 1' }, again = { thing: 'note 1' }, other = { thing: 'note 2' };
  assert.equal(windowAfter('failed', mine, mine), 'failed');
  assert.equal(windowAfter('failed', mine, mine, true), 'leave');   // the page says it
  assert.equal(windowAfter('done', mine, mine), 'leave');
  for (const open of [again, other, null]) {
    assert.equal(windowAfter('failed', mine, open), null);
    assert.equal(windowAfter('failed', mine, open, true), null);
    assert.equal(windowAfter('overtaken', mine, open), null);
  }
  assert.equal(windowAfter('overtaken', mine, mine), null);
  assert.equal(windowAfter('done', mine, other), null);
  assert.equal(windowAfter('done', mine, null), null);
});
