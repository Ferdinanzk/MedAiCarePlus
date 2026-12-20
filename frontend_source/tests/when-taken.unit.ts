// When a medicine is taken (lib/when-taken.ts). No browser needed:
//   node --experimental-strip-types --test tests/when-taken.unit.ts
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { DAY_PARTS, dayPart } from '../src/lib/day-plan.ts';
import {
  buttonTimes, clockTimes, DAY_SLOTS, EMPTY_SCHEDULE, lacksTime, metaToSend, normalizeScheduleTime, partOfTime, PRESET_TIMES,
  scheduleToSend, timeChoices, withoutTime, withTime, type ScheduleTime,
} from '../src/lib/when-taken.ts';

const src = fileURLToPath(new URL('../src/', import.meta.url));
const files = (directory: string): string[] => readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
  const path = join(directory, entry.name);
  return entry.isDirectory() ? files(path) : /\.tsx?$/.test(entry.name) ? [path] : [];
});
const schedule = (more: Partial<ScheduleTime> = {}): ScheduleTime => ({ ...EMPTY_SCHEDULE, ...more });
const SIX = (on: string[], more: object = {}) => ({ ...Object.fromEntries(
  ['morning', 'noon', 'night', 'bedtime', 'before_meals', 'after_meals'].map((slot) => [slot, on.includes(slot)])), custom_times: [], ...more });

test('the clock times of the parts of the day are the server\'s, and stand in one file of the web app', () => {
  const server = readFileSync(new URL('../../app/services/schedule.py', import.meta.url), 'utf8');
  const [, presets] = server.match(/^PRESET_TIMES = (\{.*\})/m) ?? [];
  assert.deepEqual(PRESET_TIMES, JSON.parse(presets));
  for (const path of files(src)) {
    if (path === join(src, 'lib', 'when-taken.ts')) continue;
    assert.doesNotMatch(readFileSync(path, 'utf8'), /morning:\s*['"]08:00|night:\s*['"]20:00/, `${relative(src, path)}: use when-taken.PRESET_TIMES`);
  }
});

test('when a medicine is taken is said in the same words everywhere', () => {
  const words = readFileSync(join(src, 'i18n.ts'), 'utf8');
  for (const text of ['飯前還是飯後', '需要時才吃（沒有固定時間）', '什麼時候吃？']) assert.equal(words.split(text).length, 2, `${text}: one key`);
  for (const path of files(src)) {
    if (path === join(src, 'i18n.ts')) continue;
    assert.doesNotMatch(readFileSync(path, 'utf8'), /['">](?:早上|中午|晚上|睡前|飯前|飯後)['"<]/, `${relative(src, path)}: use when-words.ts`);
  }
});

test('a changed time is the part of the day\'s own time again when it is read back', () => {
  let form = withTime(schedule(), '08:00');
  assert.deepEqual(form, schedule({ morning: true }));
  form = withTime(withoutTime(form, '08:00'), '07:00');
  assert.deepEqual(form, schedule({ custom_times: ['07:00'] }));              // the server gets 07:00 and nothing at 08:00
  assert.deepEqual(clockTimes(form), ['07:00']);
  const again = normalizeScheduleTime(JSON.stringify(scheduleToSend(form)));
  assert.deepEqual(buttonTimes(again!), { slots: { morning: '07:00', noon: null, night: null, bedtime: null }, others: [] });
  assert.deepEqual(withTime(withoutTime(again!, '07:00'), '08:00'), schedule({ morning: true }));
});

test('every time of a schedule is shown once: on its button, or beside them', () => {
  const many = schedule({ morning: true, noon: true, custom_times: ['05:40', '06:40', '06:50', '07:00', '07:09', '12:22', '23:17'] });
  const { slots, others } = buttonTimes(many);
  assert.deepEqual(slots, { morning: '08:00', noon: '12:00', night: null, bedtime: '23:17' });
  assert.deepEqual(others, ['05:40', '06:40', '06:50', '07:00', '07:09', '12:22']);
  assert.deepEqual([...Object.values(slots).filter(Boolean), ...others].sort(), clockTimes(many));
  // Afternoon and the hours before five have no button of their own; of two morning times the nearer one has the button.
  assert.deepEqual(buttonTimes(schedule({ custom_times: ['03:00', '06:00', '09:00', '15:30'] })),
    { slots: { morning: '09:00', noon: null, night: null, bedtime: null }, others: ['03:00', '06:00', '15:30'] });
  // A usual time stored as a time of its own is still the usual time.
  assert.equal(buttonTimes(schedule({ custom_times: ['20:00'] })).slots.night, '20:00');
  assert.deepEqual(withoutTime(schedule({ night: true, custom_times: ['20:00'] }), '20:00'), schedule());
});

test('a time offered for a part of the day stays in it, under the heading the Today page gives it', () => {
  const choices = DAY_SLOTS.map((slot) => [slot, timeChoices(slot)] as const);
  assert.deepEqual(choices.map(([, times]) => [times[0], times.at(-1)]),
    [['05:00', '10:30'], ['11:00', '13:30'], ['17:00', '20:30'], ['21:00', '23:30']]);
  for (const [slot, times] of choices) {
    assert.ok(times.includes(PRESET_TIMES[slot]));
    for (const time of times) {
      assert.equal(buttonTimes(schedule({ custom_times: [time] })).slots[slot], time);
      assert.equal(partOfTime(time), dayPart(`2026-12-20T${time}:00`));
    }
  }
  assert.ok(DAY_PARTS.includes(partOfTime('15:00')));
});

test('a schedule that nobody changed is posted as it was stored', () => {
  for (const stored of [
    SIX(['morning', 'noon', 'night', 'after_meals']), SIX(['morning', 'noon', 'night', 'bedtime', 'before_meals', 'after_meals']),
    SIX([], { custom_times: ['09:53'] }), SIX(['after_meals']), SIX(['night'], { weekdays: [1, 4] }),
    SIX(['morning', 'noon', 'after_meals'], { custom_times: ['05:40', '07:00', '23:17'] }),
  ]) {
    for (const value of [stored, JSON.stringify(stored)]) assert.deepEqual(scheduleToSend(normalizeScheduleTime(value)!), stored);
  }
  assert.deepEqual(scheduleToSend(normalizeScheduleTime('{"morning":true}')!), SIX(['morning']));
  assert.equal(scheduleToSend(schedule()), null);
  for (const nothing of [null, '', 'x', '[]', 5]) assert.equal(normalizeScheduleTime(nothing), null);
});

test('only "only when needed" lets a medicine go without a time; a meal mark is no time', () => {
  const times = clockTimes(schedule({ after_meals: true })).length;
  assert.equal(times, 0);
  assert.equal(lacksTime({ times, asNeeded: false }), true);
  assert.equal(lacksTime({ times, asNeeded: true }), false);
  assert.equal(lacksTime({ times, asNeeded: false, practice: true }), false);
  assert.equal(lacksTime({ times: 1, asNeeded: false }), false);
});

test('the as-needed mark is the Scan page\'s, and the paper\'s other facts are kept', () => {
  const paper = { pharmacy: '安心藥局', days: 28 };
  assert.equal(metaToSend(paper, false), paper);
  assert.equal(metaToSend(null, false), null);
  assert.equal(metaToSend(undefined, false), null);
  assert.deepEqual(metaToSend(paper, true), { ...paper, as_needed: true });
  assert.deepEqual(metaToSend({ ...paper, as_needed: true }, false), paper);
  assert.equal(metaToSend({ as_needed: true }, false), null);
});

test('whether a medicine may go without a time has one owner, asked by the form, the list and the Scan page', () => {
  const readers = files(src).filter((path) => /\blacksTime\(/.test(readFileSync(path, 'utf8'))).map((path) => relative(src, path).replaceAll('\\', '/'));
  assert.deepEqual(readers.sort(), ['components/MedicineCard.tsx', 'components/MedicineForm.tsx', 'lib/scan-questions.ts']);
  for (const path of files(src)) {
    if ([join(src, 'lib', 'when-taken.ts'), join(src, 'lib', 'scan.ts')].includes(path)) continue;
    assert.doesNotMatch(readFileSync(path, 'utf8'), /custom_times:\s*\[\.\.\./, `${relative(src, path)}: change a schedule with when-taken.withTime`);
  }
});
