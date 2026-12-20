import assert from 'node:assert/strict';
import { test } from 'node:test';
import { byTime, dayPart, dayPlan, timesLeft, type DoseState } from '../src/lib/day-plan.ts';
import { doseGroups } from '../src/lib/dose-groups.ts';
import { rememberRefusal } from '../src/lib/doses.ts';
import { calendarDays, countDays, dayState } from '../src/lib/record.ts';

const NOW = Date.parse('2026-12-15T12:00:00+08:00');
const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();
const dose = (id: number, status: string, minutes: number, more = {}) => ({
  id, med_id: id, status, scheduled_time: at(minutes), due_from: at(minutes - 30), expires_at: at(minutes + 180),
  pills_remaining: 10, units_per_dose: 1, ...more,
});
const only = (one: ReturnType<typeof dose>, protection = true) => {
  const [slot] = dayPlan([one], NOW, protection);
  return { kind: slot.kind, ...slot.doses[0] };
};

test('every state is its own, and only a dose that may be taken now can be started', () => {
  for (const [one, state, canStart, canSkip] of [
    [dose(1, 'pending', 0), 'due', true, true],
    [dose(1, 'missed', -60), 'due', true, true],                                 // late: the server still takes it
    [dose(1, 'missed', -240), 'missed', false, false],                           // past halfway to the next: not made up
    [dose(1, 'pending', -240), 'missed', false, false],                          // the same before the missed-dose job ran
    [dose(1, 'pending', 20), 'due', true, false],                                // a little early
    [dose(1, 'pending', 300), 'later', false, false],
    [dose(1, 'pending_confirmation', -60), 'awaiting', false, false],
    [dose(1, 'pending_confirmation', -240), 'awaiting', false, false],           // never "missed" while family is asked
    [dose(1, 'taken', -60), 'taken', false, false],
    [dose(1, 'skipped', -60), 'skipped', false, false],
    [dose(1, 'pending', 0, { pills_remaining: 0 }), 'empty', false, true],
  ] as const) {
    const planned = only(one);
    assert.deepEqual([planned.state, planned.canStart, planned.canSkip], [state, canStart, canSkip], `${one.status} ${one.scheduled_time}`);
  }
});

test('a dose the server just refused is blocked, with the reason', () => {
  rememberRefusal({ detail: 'dose_too_soon', intk_id: 70, next_allowed_at: at(90) }, 70, NOW);
  const planned = only(dose(70, 'pending', 0));
  assert.deepEqual([planned.state, planned.canStart, planned.block?.reason], ['blocked', false, 'too_soon']);
});

test('with overdose protection off any open dose can be started, and a later one still says later', () => {
  assert.deepEqual([only(dose(1, 'missed', -240), false).state, only(dose(1, 'missed', -240), false).canStart], ['due', true]);
  assert.deepEqual([only(dose(1, 'pending', 300), false).state, only(dose(1, 'pending', 300), false).canStart], ['later', true]);
});

test('the day is by time; the first page\'s dose makes its time the one to do now, and comes first in it', () => {
  const plan = dayPlan([dose(1, 'taken', -240), dose(2, 'taken', 0), dose(3, 'pending', 0), dose(4, 'pending', 0), dose(5, 'pending', 400)], NOW);
  assert.deepEqual(plan.map(({ kind }) => kind), ['closed', 'now', 'later']);
  assert.deepEqual(plan[1].doses.map(({ dose: { id }, main }) => [id, main]), [[3, true], [4, false], [2, false]]);
  assert.deepEqual(timesLeft(plan).map((slot) => slot.at), [at(0), at(400)]);
});

test('a medicine without pills leaves the filled button to another one of its time', () => {
  const [slot] = dayPlan([dose(1, 'pending', 0, { pills_remaining: 0 }), dose(2, 'pending', 0)], NOW);
  assert.deepEqual(slot.doses.map(({ dose: { id }, state, main }) => [id, state, main]), [[2, 'due', true], [1, 'empty', false]]);
  assert.equal(slot.kind, 'now');
});

test('a dose that waits for an answer stays open beside the one to take now, and is not "still to take"', () => {
  const plan = dayPlan([dose(1, 'pending_confirmation', -120), dose(2, 'pending', 0)], NOW);
  assert.deepEqual(plan.map(({ kind }) => kind), ['open', 'now']);
  assert.deepEqual(timesLeft(plan).map((slot) => slot.at), [at(0)]);
  assert.equal(dayPlan([dose(1, 'pending_confirmation', -120)], NOW)[0].kind, 'now');
});

test('doses of one minute are one time; a dose without a time comes last', () => {
  const groups = byTime([{ scheduled_time: null }, { scheduled_time: at(10) }, { scheduled_time: at(0) }, { scheduled_time: at(0.5) }]);
  assert.deepEqual(groups.map((group) => [group.at, group.doses.length]), [[at(0), 2], [at(10), 1], [null, 1]]);
});

test('doses of one time that became the same are said together; two different times each say their own', () => {
  const one = (id: number, status: string, minutes = 0) => ({ id, status, taken_at: status === 'taken' ? at(minutes) : null });
  const groups = (doses: ReturnType<typeof one>[]) => doseGroups(doses, ({ status }) => status as DoseState).map(({ state, doses: same }) => [state, same.map(({ id }) => id)]);
  assert.deepEqual(groups([one(1, 'taken', 5), one(2, 'skipped'), one(3, 'taken', 5), one(4, 'missed')]), [['missed', [4]], ['skipped', [2]], ['taken', [1, 3]]]);
  assert.deepEqual(groups([one(1, 'taken', 100), one(2, 'taken', 5), one(3, 'taken', 5)]), [['taken', [2, 3]], ['taken', [1]]]);
  assert.deepEqual(groups([one(1, 'taken', 9), one(2, 'taken', 5), one(3, 'taken', 7)]), [['taken', [2, 3, 1]]]);   // one after another
  assert.deepEqual(groups([]), []);
});

test('the usual times have the headings the medicine form gives them', () => {
  const local = (hour: number) => new Date(2026, 11, 15, hour).toISOString();
  assert.deepEqual([3, 8, 12, 15, 20, 22].map((hour) => dayPart(local(hour))), ['dawn', 'morning', 'noon', 'afternoon', 'evening', 'bedtime']);
});

test('one mark per day: missed, waiting for family, not recorded and skipped are never the same, and today is not judged', () => {
  const counts = (more: object) => ({ day: '2026-12-10', due: 4, taken: 3, missed: 0, skipped: 0, awaiting: 0, overdue: 0, ...more });
  const mark = (more: object) => dayState(counts(more), '2026-12-10', '2026-12-15');
  assert.equal(mark({ taken: 4 }), 'all');
  assert.equal(mark({ missed: 1 }), 'missed');
  assert.equal(mark({ awaiting: 1 }), 'awaiting');
  assert.equal(mark({ overdue: 1 }), 'unrecorded');
  assert.equal(mark({ skipped: 1 }), 'skipped');
  assert.equal(mark({ taken: 1, missed: 1, awaiting: 1, skipped: 1 }), 'missed');
  assert.equal(mark({ taken: 2, awaiting: 1, skipped: 1 }), 'awaiting');
  assert.equal(dayState(undefined, '2026-12-10', '2026-12-15'), 'none');
  assert.equal(dayState({ ...counts({ missed: 1 }), day: '2026-12-15' }, '2026-12-15', '2026-12-15'), 'today');
  assert.equal(countDays([counts({ taken: 4 }), { ...counts({ missed: 1 }), day: '2026-12-15' }], '2026-12-15').missed, 0);
});

test('the calendar has whole weeks from Monday, and days outside the period are empty', () => {
  const days = calendarDays('2026-12-09', '2026-12-15');   // Wednesday to Tuesday
  assert.equal(days.length, 14);
  assert.deepEqual(days.slice(0, 3), [null, null, '2026-12-09']);
  assert.deepEqual(days.slice(7, 10), ['2026-12-14', '2026-12-15', null]);
});
