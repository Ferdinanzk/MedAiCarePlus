import assert from 'node:assert/strict';
import { test } from 'node:test';
import { lastTaken, nextStep } from '../src/lib/next-step.ts';

const NOW = Date.parse('2026-12-15T12:00:00+08:00');
const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();
const dose = (id: number, status: string, minutes: number, more = {}) => ({
  id, med_id: id, status, scheduled_time: at(minutes), due_from: at(minutes - 30), expires_at: at(minutes + 180),
  taken_at: null as string | null, ...more,
});

test('a dose to take now comes before one that waits for an answer, and says how many more can be taken', () => {
  const step = nextStep([dose(1, 'pending_confirmation', -240), dose(2, 'pending', 0), dose(3, 'pending', 0), dose(4, 'pending', 300)], NOW);
  assert.equal(step.kind, 'due');
  assert.ok(step.kind === 'due' && step.dose.id === 2 && step.block === null && step.others === 1);
});

test('a dose that waits for an answer comes before the next one of the day', () => {
  const step = nextStep([dose(1, 'pending_confirmation', -240), dose(4, 'pending', 300)], NOW);
  assert.ok(step.kind === 'awaiting' && step.dose.id === 1);
});

test('a missed dose that expired is never offered; the next one is named', () => {
  const step = nextStep([dose(1, 'missed', -240), dose(4, 'pending', 300)], NOW);
  assert.ok(step.kind === 'later' && step.dose.id === 4);
});

test('nothing left, and no medicine at all, are two different answers', () => {
  assert.equal(nextStep([dose(1, 'taken', -240), dose(2, 'missed', -240)], NOW).kind, 'done');
  assert.equal(nextStep([], NOW).kind, 'none');
});

test('the last taken dose is the newest by the time it was taken', () => {
  const doses = [dose(1, 'taken', -240, { taken_at: at(-100) }), dose(2, 'taken', -300, { taken_at: at(-20) }), dose(3, 'pending', 0)];
  assert.equal(lastTaken(doses)?.id, 2);
  assert.equal(lastTaken([dose(3, 'pending', 0)]), undefined);
});
