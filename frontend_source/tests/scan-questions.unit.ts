// What the Scan page asks about a medicine (lib/scan-questions.ts). No browser needed:
//   node --experimental-strip-types --test tests/scan-questions.unit.ts
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { draftFrom, sortDrafts, withAsNeeded } from '../src/lib/scan.ts';
import type { ActiveMedicine, MedicineDraft, ScanResult, ScannedMedicine } from '../src/lib/scan.ts';
import { howRead, openQuestion, timesSuggested, unread, type Question } from '../src/lib/scan-questions.ts';

const TODAY = '2026-12-19';
const SIX = (on: string[]) => Object.fromEntries(
  ['morning', 'noon', 'night', 'bedtime', 'before_meals', 'after_meals'].map((slot) => [slot, on.includes(slot)]));
/** A line of a bag on which everything was read. */
const medicine = (changes: Partial<ScannedMedicine> = {}): ScannedMedicine => ({
  med_name: 'VITACOBAL', dosage: '5mg', quantity: '15 錠', pill_count: 15, frequency_text: '一天3次', instructions: '一天3次',
  times_per_day: 3, interval_hours: null, days: 5, amount_each_intake: '1錠', units_per_dose: 1, dose_form: 'solid_oral',
  as_needed: false, schedule_time: SIX(['morning', 'noon', 'night', 'after_meals']), schedule_source: 'text', stock: 15,
  total_intake: '', intake_time_label: '', warning: '', pill_description: '', clinical_uses: '', manufacturer: '', ...changes,
});
const paper = (med: ScannedMedicine, changes: Partial<ScanResult> = {}): ScanResult => ({
  ...med, hospital: 'N/A', prescription_no: 'N/A', use_before: 'N/A', physician: 'N/A', pharmacist: 'N/A', patient_name: 'N/A',
  date_dispensed: TODAY, visit_date: TODAY, medications: [med], ...changes,
});
const inList = (changes: Partial<ActiveMedicine> = {}): ActiveMedicine => ({
  id: 5, name: 'VITACOBAL', dosage: '5mg', dose_form: 'solid_oral', units_per_dose: 1, use_before: '2026-12-20', pills_remaining: 6,
  schedule_time: SIX(['morning', 'noon', 'night', 'after_meals']), prescription_meta: { date_dispensed: '2026-12-01', course_end: '2026-12-20' },
  min_interval_minutes: null, max_daily_doses: null, ...changes,
});
const card = (med: ScannedMedicine, result = paper(med), list: ActiveMedicine[] = []): MedicineDraft =>
  sortDrafts([draftFrom(med, result, TODAY)], list, result, TODAY)[0];
const none: ReadonlySet<Question> = new Set();

test('a medicine on which everything was read asks nothing', () => {
  const med = medicine();
  assert.deepEqual(unread(card(med), paper(med)), []);
  assert.equal(openQuestion(card(med), paper(med), TODAY, none), null);
});

test('the badge beside the name says only what is known about how the medicine was read', () => {
  const badge = (med: ScannedMedicine, answered = none, list: ActiveMedicine[] = [], result = paper(med)) => howRead(card(med, result, list), result, TODAY, answered);
  const named = { frequency_text: '早中晚飯後', instructions: '早中晚飯後' };
  assert.equal(badge(medicine(named)), 'all');
  // The bag gives only a number of doses: the clock times are the page's suggestion, so not everything was read.
  assert.equal(badge(medicine()), null);
  // How much to take comes before anything else that was not read, for drops and creams too (one unit is a guess).
  assert.equal(badge(medicine({ ...named, units_per_dose: null, days: null })), 'amount');
  assert.equal(badge(medicine({ ...named, units_per_dose: null, dose_form: 'other' })), 'amount');
  assert.equal(badge(medicine({ ...named, days: null })), 'some');
  // What the patient filled in was not read: nothing is claimed.
  assert.equal(badge(medicine({ ...named, units_per_dose: null }), new Set<Question>(['amount'])), null);
  assert.equal(badge(medicine({ ...named, days: null }), new Set<Question>(['days'])), null);
  // A medicine that cannot be added is not judged.
  assert.equal(badge(medicine({ ...named, med_use_before: '2026-01-01' })), null);
});

test('what the patient types never turns into "every line was read", and a correction does not take it away', () => {
  const named = { frequency_text: '早中晚飯後', instructions: '早中晚飯後' };
  const after = (med: ScannedMedicine, change: Partial<MedicineDraft>, answered: Question[], list: ActiveMedicine[] = []) => {
    const result = paper(med);
    return howRead(sortDrafts([{ ...card(med, result, list), ...change }], list, result, TODAY)[0], result, TODAY, new Set(answered));
  };
  const slots = (on: string[]) => SIX(on) as MedicineDraft['slots'];
  // Each thing the photo did not give, filled in and the question about it closed.
  for (const [what, med, change, answered] of [
    ['the days', { ...named, days: null }, { days: '5' }, ['days']],
    ['the tablets', { ...named, stock: null, pill_count: null }, { stock: '15' }, ['stock']],
    ['the name', { ...named, med_name: 'N/A' }, { name: 'VITACOBAL' }, ['name']],
    ['the times', { schedule_time: SIX(['after_meals']), schedule_source: 'none', times_per_day: null }, { slots: slots(['morning', 'after_meals']) }, ['times']],
    ['before or after meals', { ...named, schedule_time: SIX(['morning', 'noon', 'night']) }, { slots: slots(['morning', 'noon', 'night', 'after_meals']) }, ['meals']],
    ['the amount', { ...named, units_per_dose: null }, { unitsPerDose: '2' }, ['amount']],
    // The bag gives a number of doses, the page suggested the clock times, and the patient changed them.
    ['times that were only suggested', {}, { slots: slots(['morning', 'night', 'after_meals']) }, ['times']],
  ] as const) {
    assert.equal(after(medicine(med), change, [...answered]), null, what);
  }
  // The same for a new bag of a medicine in the list, plain or to be checked first.
  assert.equal(after(medicine({ ...named, stock: null, pill_count: null }), { stock: '15' }, ['stock'], [inList()]), null);
  assert.equal(after(medicine({ ...named, days: null }), { days: '5' }, ['days'], [inList({ dosage: '10mg' })]), null);
  assert.equal(after(medicine({ ...named, units_per_dose: null }), {}, [], [inList()]), null);   // a plain renewal does not ask for it
  // Which of two medicines a bag is for has nothing to do with how it was read.
  assert.equal(after(medicine(named), {}, [], [inList(), inList({ id: 6 })]), 'all');
  // Everything was read, and the patient corrects a letter: it was read all the same.
  assert.equal(after(medicine(named), { name: 'VITACOBALE' }, []), 'all');
});

test('each value the photo did not give is asked, one after the other', () => {
  const med = medicine({
    med_name: 'N/A', schedule_time: SIX([]), units_per_dose: null, days: null, stock: null, times_per_day: null,
  });
  const result = paper(med);
  const order: Question[] = ['times', 'amount', 'meals', 'days'];
  const answered = new Set<Question>();
  assert.equal(openQuestion(card(med), result, TODAY, answered), 'name');
  const named = { ...card(med), name: 'VITACOBAL' };
  const timed = { ...named, slots: { ...named.slots, morning: true } };
  for (const question of order) {
    assert.equal(openQuestion(question === 'times' ? named : timed, result, TODAY, answered), question);
    answered.add(question);
  }
  assert.equal(openQuestion(timed, result, TODAY, answered), 'stock');
  assert.equal(openQuestion({ ...timed, stock: '15' }, result, TODAY, answered), null);
});

test('a medicine without a time is asked about until it has one or is for when needed; a meal mark is no time', () => {
  const med = medicine({ schedule_time: SIX(['after_meals']), schedule_source: 'none', times_per_day: null });
  const every = new Set<Question>(['times', 'most', 'meals', 'days', 'stock']);
  assert.equal(openQuestion(card(med), paper(med), TODAY, every), 'times');
  assert.equal(openQuestion(withAsNeeded(card(med), true), paper(med), TODAY, every), null);
  assert.equal(openQuestion(withAsNeeded(card(med), true), paper(med), TODAY, none), 'most');
});

test('one tablet a time is only a guess when the photo gave no amount, and so is a course that starts today', () => {
  const med = medicine({ units_per_dose: null });
  assert.equal(card(med).unitsPerDose, '1');
  assert.equal(openQuestion(card(med), paper(med), TODAY, none), 'amount');
  const undated = paper(medicine(), { date_dispensed: 'N/A', visit_date: 'N/A' });
  assert.equal(openQuestion(card(medicine(), undated), undated, TODAY, none), 'start');
});

test('an answer "the bag does not say" never settles what a medicine cannot be saved without', () => {
  const med = medicine({ med_name: 'N/A', stock: null });
  const all = new Set<Question>(['name', 'stock']);
  assert.equal(openQuestion(card(med), paper(med), TODAY, all), 'name');
  assert.equal(openQuestion({ ...card(med), name: 'A' }, paper(med), TODAY, all), 'stock');
  // A number that was typed and cannot be used is asked again, too.
  assert.equal(openQuestion({ ...card(medicine()), days: '400' }, paper(medicine()), TODAY, new Set<Question>(['days'])), 'days');
});

test('drops have no tablets and no meals to ask about; a medicine for when needed is asked its daily maximum', () => {
  const drops = medicine({ dose_form: 'other', units_per_dose: null, schedule_time: SIX(['morning']) });
  assert.deepEqual(unread(card(drops), paper(drops)), []);
  const needed = medicine({ as_needed: true, times_per_day: null, schedule_time: SIX(['after_meals']), days: null });
  assert.deepEqual(unread(card(needed), paper(needed)), ['most']);
});

test('dose times made from a count alone are said to be a suggestion, until the patient changes them', () => {
  const med = medicine();   // 一天3次: the bag names no time of day
  assert.equal(timesSuggested(card(med)), true);
  const changed = { ...card(med), slots: { ...card(med).slots, noon: false, bedtime: true } };
  assert.equal(timesSuggested(changed), false);
  for (const text of ['每日1次 早上飯後', '三餐飯後', '1# HS', 'TID PC', 'every morning']) {
    const named = medicine({ frequency_text: text, instructions: text });
    assert.equal(timesSuggested(card(named)), false, text);
  }
  assert.equal(timesSuggested(card(medicine({ schedule_source: 'icons' }))), false);
});

test('a card that cannot be added asks nothing, and a saved one neither', () => {
  const med = medicine({ units_per_dose: null });
  const ended = paper(med, { date_dispensed: '2026-12-01' });
  assert.equal(card(med, ended).block, 'ended');
  assert.equal(openQuestion(card(med, ended), ended, TODAY, none), null);
  const sameBag = inList({ prescription_meta: { date_dispensed: TODAY } });
  assert.equal(card(med, paper(med), [sameBag]).kind, 'same_bag');
  assert.equal(openQuestion(card(med, paper(med), [sameBag]), paper(med), TODAY, none), null);
  assert.equal(openQuestion({ ...card(med), status: 'saved' }, paper(med), TODAY, none), null);
});

test('a plain renewal asks nothing about how the medicine is taken; a "check first" one asks what it would write', () => {
  const bare = medicine({ units_per_dose: null, schedule_time: SIX(['morning', 'noon', 'night']) });
  const same = inList({ schedule_time: SIX(['morning', 'noon', 'night']) });
  assert.equal(card(bare, paper(bare), [same]).kind, 'renew');
  assert.deepEqual(unread(card(bare, paper(bare), [same]), paper(bare)), []);
  const two = inList({ units_per_dose: 2 });
  assert.equal(card(bare, paper(bare), [two]).kind, 'renew_check');
  assert.deepEqual(unread(card(bare, paper(bare), [two]), paper(bare)), ['amount', 'meals']);
  // No dose time on the paper: the stored times and meal marks stay, so the card's meals are not asked.
  const noTimes = medicine({ schedule_time: SIX([]), schedule_source: 'none', times_per_day: null });
  assert.equal(card(noTimes, paper(noTimes), [two]).kind, 'renew_check');
  assert.deepEqual(unread(card(noTimes, paper(noTimes), [two]), paper(noTimes)), []);
  // Without days the old last day stays, though the bag has pills for longer.
  const noDays = medicine({ days: null });
  assert.deepEqual(unread(card(noDays, paper(noDays), [inList()]), paper(noDays)), ['days']);
  // Two medicines with the name: first which one.
  const both = card(medicine(), paper(medicine()), [inList(), inList({ id: 6 })]);
  assert.equal(openQuestion(both, paper(medicine()), TODAY, new Set<Question>(['which'])), 'which');
});

test('the words read from the photo are shown only as what was read, never as the value', () => {
  const src = fileURLToPath(new URL('../src/', import.meta.url));
  const places = ['lib/scan-words.ts', 'components/scan/MedicineQuestion.tsx'];
  for (const [file, uses] of [['lib/scan-words.ts', 1], ['components/scan/MedicineQuestion.tsx', 1], ['components/scan/MedicineCheck.tsx', 0],
    ['components/scan/SaveStep.tsx', 0], ['components/scan/RenewalBox.tsx', 0], ['pages/Scan.tsx', 0]] as const) {
    const found = readFileSync(join(src, file), 'utf8').match(/amount_each_intake/g)?.length ?? 0;
    assert.equal(found, uses, `${file}: ${places.includes(file) ? 'only the box of what was read, or the question about it' : 'show what is sent (scan-cards.sentBody)'}`);
  }
  // Every value comes from the body of the post: the texts take it, not the card.
  const words = readFileSync(join(src, 'lib/scan-words.ts'), 'utf8');
  for (const name of ['amountText', 'stockText', 'timesText', 'mealsText']) assert.match(words, new RegExp(`const ${name} = \\(t: TFunction, sent: SentBody\\)`), name);
});

test('which question the Scan page asks next has one owner', () => {
  const src = fileURLToPath(new URL('../src/', import.meta.url));
  const files = (directory: string): string[] => readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name);
    return entry.isDirectory() ? files(path) : /\.tsx?$/.test(entry.name) ? [path] : [];
  });
  // Reading what the photo did not give from the paper's own line is the owner's job.
  for (const path of files(src)) {
    if ([join(src, 'lib', 'scan-questions.ts'), join(src, 'lib', 'scan.ts')].includes(path)) continue;
    assert.doesNotMatch(readFileSync(path, 'utf8'), /source\.units_per_dose|courseStart\([^)]*, ''\)/, relative(src, path));
  }
});
