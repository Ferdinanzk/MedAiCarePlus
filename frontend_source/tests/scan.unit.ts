// The Scan page's drafts and save payloads (lib/scan.ts). No browser needed:
//   node --experimental-strip-types --test tests/scan.unit.ts
// The scan is shaped like the server's answer for a three-row pharmacy receipt (made-up names and numbers).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import {
  activeMedicineOf, autoRecordable, cardProblem, courseStart, doseLimits, draftFrom, draftProblem, lastDayFor,
  medicationPayload, medicinesOf, renewalPayload, sameName, sameStrength, sameWay, saveErrorKey, slotsForCount,
  sortDrafts, useBeforeOf, withAsNeeded, withDays, withSlot, withTimesPerDay, withoutCustomTime,
} from '../src/lib/scan.ts';
import type { ActiveMedicine, MedicineDraft, ScanResult, ScannedMedicine } from '../src/lib/scan.ts';
import { GOLDEN_FILE, expectedOf } from './scan_parity.gen.ts';
import type { ParityCase } from './scan_parity.gen.ts';

const SIX = (on: string[]) => Object.fromEntries(
  ['morning', 'noon', 'night', 'bedtime', 'before_meals', 'after_meals'].map((slot) => [slot, on.includes(slot)]));

const medicine = (changes: Partial<ScannedMedicine>): ScannedMedicine => ({
  med_name: 'VITACOBAL CAPSULES 0', dosage: 'N/A', quantity: '15 錠', pill_count: 15, unit: '錠',
  frequency_text: '一天3次', instructions: '一天3次', times_per_day: 3, interval_hours: null, days: 5,
  amount_each_intake: 'N/A', units_per_dose: 1, form: 'capsule', dose_form: 'solid_oral', as_needed: false,
  schedule_time: SIX(['morning', 'noon', 'night']), schedule_source: 'text', stock: 15,
  total_intake: '15錠 (3次/天 × 1錠/次 × 5天)', intake_time_label: '一天3次 [早上 | 中午 | 晚上]', warning: 'N/A',
  pill_description: 'N/A', clinical_uses: 'N/A', manufacturer: 'N/A', ...changes,
});

const drops = medicine({
  med_name: 'OTOMYX OTIC DROPS.', quantity: '1 瓶', pill_count: 1, unit: '瓶', frequency_text: '一天2次',
  instructions: '一天2次', times_per_day: 2, units_per_dose: null, form: 'ear_drops', dose_form: 'other',
  schedule_time: SIX(['morning', 'night']), stock: 10, total_intake: 'N/A (partial: 2次/天 × 5天)',
});

const scan = (changes: Partial<ScanResult> = {}): ScanResult => {
  const meds = [medicine({}), medicine({ med_name: 'GASTRO F.C. TABLETS', form: 'tablet', unit: 'TAB' }), drops];
  return {
    ...meds[0], hospital: 'N/A', pharmacy: '安心藥局', prescription_no: 'N/A', use_before: 'N/A', physician: 'N/A',
    pharmacist: '林小青', patient_name: '王小華', date_dispensed: '2026-09-28', visit_date: '2026-09-28',
    document_type: 'pharmacy_receipt', medications: meds, ...changes,
  };
};

const TODAY = '2026-10-04';
/** The receipt dispensed yesterday: its five-day course is still running. */
const current = (changes: Partial<ScanResult> = {}) =>
  scan({ date_dispensed: '2026-10-03', visit_date: '2026-10-03', ...changes });

test('every medicine of the scan becomes a draft; an older server answer is one medicine', () => {
  assert.deepEqual(medicinesOf(scan()).map((m) => m.med_name),
    ['VITACOBAL CAPSULES 0', 'GASTRO F.C. TABLETS', 'OTOMYX OTIC DROPS.']);
  const legacy = scan({ medications: undefined });
  assert.deepEqual(medicinesOf(legacy).map((m) => m.med_name), ['VITACOBAL CAPSULES 0']);
});

test('the course runs from the dispensing date for its days; without days the printed use-before date', () => {
  assert.equal(courseStart(scan(), TODAY), '2026-09-28');
  assert.equal(courseStart(scan({ date_dispensed: 'N/A', visit_date: 'N/A' }), TODAY), TODAY);
  assert.equal(lastDayFor('2026-09-28', 5), '2026-10-02');
  assert.equal(lastDayFor('2026-12-30', 5), '2027-01-03');
  assert.equal(lastDayFor('2026-09-28', null, '2027-03-31'), '2027-03-31');
  assert.equal(lastDayFor('2026-09-28', null, 'N/A'), '');
});

test('a draft starts from what the paper says', () => {
  const draft = draftFrom(drops, current(), TODAY);
  assert.equal(draft.include, true);
  assert.equal(draft.name, 'OTOMYX OTIC DROPS.');
  assert.equal(draft.doseForm, 'other');
  assert.equal(draft.stock, '10');
  assert.equal(draft.unitsPerDose, '1');
  assert.equal(draft.timesPerDay, '2');
  assert.equal(draft.lastDay, '2026-10-07');
  assert.deepEqual(draft.slots, SIX(['morning', 'night']));
  assert.equal(draftProblem(draft, TODAY), null);
});

test('a course that ended by the paper starts unticked and cannot be saved until its last day changes', () => {
  // Dispensed 28 Sep for 5 days: the last day was 2 Oct, two days before the scan.
  const draft = draftFrom(medicine({}), scan(), TODAY);
  assert.equal(draft.lastDay, '2026-10-02');
  assert.equal(draft.include, false);
  assert.equal(draftProblem({ ...draft, include: true }, TODAY), 'lastDayPast');
  assert.equal(draftProblem({ ...draft, lastDay: '' }, TODAY), null);
  assert.equal(draftProblem({ ...draft, lastDay: TODAY }, TODAY), null);       // today is still a day of the course
});

test('the stock is never a count of bottles, and less than one dose on hand cannot be saved', () => {
  // The server could not count the doses of a bottle used as needed: nothing is prefilled.
  const prnDrops = { ...drops, stock: null, as_needed: true, schedule_time: SIX([]) };
  const draft = draftFrom(prnDrops, current(), TODAY);
  assert.equal(draft.stock, '');
  assert.equal(draftProblem(draft, TODAY), 'stockLow');
  assert.equal(draftProblem({ ...draft, stock: '0.5' }, TODAY), 'stockLow');
  assert.equal(draftProblem({ ...draft, stock: '20' }, TODAY), null);
  // An older server answer without `stock`: a tablet's printed count is its stock, a bottle's is not.
  const older = (med: ScannedMedicine) => {
    const copy: Partial<ScannedMedicine> = { ...med };
    delete copy.stock;
    return copy as ScannedMedicine;
  };
  assert.equal(draftFrom(older(drops), current(), TODAY).stock, '');
  assert.equal(draftFrom(older(medicine({})), current(), TODAY).stock, '15');
  // Two tablets a dose need at least two on hand.
  assert.equal(draftProblem({ ...draftFrom(medicine({}), current(), TODAY), stock: '1', unitsPerDose: '2' }, TODAY),
    'stockLow');
});

test('an as-needed medicine keeps its daily maximum apart from its dose times', () => {
  const prn = medicine({ schedule_time: SIX([]), times_per_day: 3, as_needed: true, interval_hours: 6 });
  let draft = draftFrom(prn, current(), TODAY);
  assert.equal(draft.asNeeded, true);
  assert.equal(draft.maxDaily, '3');
  assert.equal(draft.timesPerDay, '');                 // no fixed times
  draft = { ...draft, maxDaily: '4' };                 // the user corrects the maximum: no times appear
  assert.deepEqual(draft.slots, SIX([]));
  let body = medicationPayload(draft, current());
  assert.equal(body.schedule_time, null);
  assert.equal(body.max_daily_doses, 4);
  assert.equal(body.min_interval_minutes, 360);
  assert.equal(draftProblem({ ...draft, maxDaily: '30' }, TODAY), 'maxDaily');
  // Switched off, it becomes a scheduled medicine; switched on again, the maximum comes back from the paper.
  draft = withAsNeeded(withTimesPerDay(withAsNeeded(draft, false), '2'), true);
  assert.deepEqual(draft.slots, SIX(['morning', 'night']));
  assert.equal(draft.maxDaily, '4');
  body = medicationPayload(withAsNeeded({ ...draft, maxDaily: '' }, true), current());
  assert.equal(body.max_daily_doses, 3);               // the paper's count
  // A range on the paper: the upper end is the maximum.
  assert.equal(draftFrom({ ...prn, max_per_day: 4 }, current(), TODAY).maxDaily, '4');
});

test('a printed range allows its upper count, and every other day keeps two days apart', () => {
  const range = draftFrom(medicine({ times_per_day: 3, max_per_day: 4 }), current(), TODAY);
  assert.deepEqual(doseLimits(range), { max_daily_doses: 4 });
  assert.deepEqual(doseLimits(draftFrom(medicine({}), current(), TODAY)), {});
  const qod = draftFrom(medicine({ times_per_day: null, interval_hours: 48, schedule_time: SIX([]) }), current(), TODAY);
  assert.deepEqual(doseLimits(withSlot(qod, 'morning', true)), { min_interval_minutes: 2760 });
});

test('names are compared without case, spaces or dots; strengths the same way', () => {
  assert.equal(sameName('Otomyx Otic Drops', 'OTOMYX OTIC DROPS.'), true);
  assert.equal(sameName('', ''), false);
  assert.equal(sameStrength('N/A', ''), 'same');
  assert.equal(sameStrength('500 mg', '500MG'), 'same');
  assert.equal(sameStrength('500mg', ''), 'unknown');
  assert.equal(sameStrength('500mg', '250mg'), 'different');
});

// ── kinds, blocks and the renewal ──
// The patient's list holds this medicine unless a test says otherwise: dispensed 28 Sep, its course ends 7 Oct.
const IN_LIST: ActiveMedicine = {
  id: 5, name: 'Vitacobal Capsules 0', dosage: null, dose_form: 'solid_oral', units_per_dose: 1,
  schedule_time: SIX(['morning', 'noon', 'night']), use_before: '2026-10-07', pills_remaining: 6,
  prescription_meta: { date_dispensed: '2026-09-28', course_end: '2026-10-07' },
  min_interval_minutes: null, max_daily_doses: null,
};
const inList = (changes: Partial<ActiveMedicine> = {}): ActiveMedicine => ({ ...IN_LIST, ...changes });
const draftsOf = (result: ScanResult) => medicinesOf(result).map((med) => draftFrom(med, result, TODAY));
const sorted = (result: ScanResult, medicines: ActiveMedicine[] = [inList()]) =>
  sortDrafts(draftsOf(result), medicines, result, TODAY);
/** One medicine on the paper, dispensed 3 Oct for 5 days, 15 on hand. */
const oneMedicine = (changes: Partial<ScannedMedicine> = {}, paper: Partial<ScanResult> = {}) =>
  current({ medications: [medicine(changes)], ...paper });

test('a newer bag renews, days after the old last day', () => {
  const [first] = sorted(current());
  assert.equal(first.kind, 'renew');
  assert.equal(first.block, null);
  assert.equal(first.include, false);                    // never by itself: the patient ticks it
  assert.deepEqual(first.renewal,
    { medId: 5, addPills: 15, oldPills: 6, oldLastDay: '2026-10-07', newLastDay: '2026-10-12', fromDays: true });
});

test('an old course that is over starts on the dispensing date', () => {
  const over = inList({ use_before: '2026-09-30', prescription_meta: { date_dispensed: '2026-09-28', course_end: '2026-09-30' } });
  assert.equal(sorted(current(), [over])[0].renewal?.newLastDay, '2026-10-07');
});

test('the same dispensing date is the same bag', () => {
  const [first] = sorted(current(), [inList({ prescription_meta: { date_dispensed: '2026-10-03', course_end: '2026-10-07' } })]);
  assert.equal(first.kind, 'same_bag');
  assert.equal(first.include, false);
  assert.equal(first.block, null);
});

test('a visit date never decides', () => {
  assert.equal(sorted(current({ date_dispensed: 'N/A', visit_date: '2026-10-03' }))[0].kind, 'renew_check');
});

test('a medicine added by hand', () => {
  const byHand = inList({ prescription_meta: null, schedule_time: null });
  assert.doesNotThrow(() => sorted(current(), [byHand]));
  assert.equal(sorted(current(), [byHand])[0].kind, 'renew_check');
});

test('a changed dose time', () => {
  assert.equal(sorted(current(), [inList({ schedule_time: SIX(['morning', 'night']) })])[0].kind, 'renew_check');
});

test('a bag in the morning is the morning the patient has set: a refill keeps breakfast at seven', () => {
  const atSeven = inList({ schedule_time: { ...SIX(['noon', 'night']), custom_times: ['07:00'] } });
  const result = current();
  const [first] = sorted(result, [atSeven]);
  assert.equal(sameWay(first, atSeven), 'same');
  assert.equal(first.kind, 'renew');                              // only pills: nothing about the times is written
  // Where something else differs, the confirmed renewal writes the patient's own time, not eight o'clock.
  const [check] = sorted(result, [{ ...atSeven, units_per_dose: 2 }]);
  assert.equal(check.kind, 'renew_check');
  const sent = renewalPayload(check, result).schedule_time!;
  assert.deepEqual([sent.morning, sent.noon, sent.night, sent.custom_times], [false, true, true, ['07:00']]);
  // Another number of doses a day is still a change.
  const twice = inList({ schedule_time: { ...SIX(['night']), custom_times: ['07:00'] } });
  assert.equal(sorted(result, [twice])[0].kind, 'renew_check');
});

test('a strength on one side only', () => {
  const result = oneMedicine({ dosage: '500mg' });
  const [first] = sorted(result);
  assert.equal(sameWay(first, inList()), 'unknown');
  assert.equal(first.kind, 'renew_check');
});

test('two medicines with the name', () => {
  const medicines = [inList(), inList({ id: 6 })];
  const result = current();
  const [first, ...rest] = sorted(result, medicines);
  assert.equal(first.kind, 'renew_check');
  assert.deepEqual(first.matchIds, [5, 6]);
  assert.equal(first.renewal, null);
  // The patient picks which one on the card.
  const picked = sortDrafts([{ ...first, targetId: 6 }, ...rest], medicines, result, TODAY)[0];
  assert.equal(picked.renewal?.medId, 6);
});

test('no course end: pills only', () => {
  const [first] = sorted(current(), [inList({ use_before: null, prescription_meta: { date_dispensed: '2026-09-28' } })]);
  assert.equal(first.kind, 'renew');
  assert.equal(first.renewal?.newLastDay, '');
});

test('a course end and unreadable days', () => {
  const [first] = sorted(oneMedicine({ days: null }));
  assert.equal(first.kind, 'renew_check');
  assert.equal(first.renewal?.newLastDay, '');
});

test('a renewal that ends in the past', () => {
  const old = inList({ use_before: '2026-08-01', prescription_meta: { date_dispensed: '2026-07-01', course_end: '2026-08-01' } });
  const [first] = sorted(current({ date_dispensed: '2026-09-01', visit_date: '2026-09-01' }), [old]);
  assert.equal(first.kind, 'renew');
  assert.equal(first.renewal?.newLastDay, '2026-09-05');
  assert.equal(first.block, 'ended');
  assert.equal(first.include, false);
});

test('twice on one photo', () => {
  const [first, second] = sorted(current({ medications: [medicine({}), medicine({})] }), []);
  assert.equal(second.kind, 'repeated');
  assert.equal(second.include, false);
  assert.equal(first.kind, 'new');
  assert.equal(first.include, true);
});

test('a new medicine whose course ended', () => {
  const [first] = sorted(current({ date_dispensed: '2026-09-20', visit_date: '2026-09-20' }), []);
  assert.equal(first.kind, 'new');
  assert.equal(first.block, 'ended');
  assert.equal(first.include, false);
});

test("the medicine's own date has passed", () => {
  const [first] = sorted(oneMedicine({ med_use_before: '2026-09-30' }), []);
  assert.equal(first.block, 'expired');
  assert.equal(first.include, false);
  assert.equal(first.lastDay, '2026-10-07');              // the course itself still runs
});

test("a bag with one medicine: the paper's date blocks", () => {
  const [first] = sorted(oneMedicine({}, { document_type: 'medicine_bag', use_before: '2026-09-30' }), []);
  assert.equal(first.block, 'expired');
});

test("a receipt's date never blocks", () => {
  const drafts = sorted(current({ use_before: '2026-09-30' }));
  assert.equal(drafts.length, 3);
  assert.deepEqual(drafts.map((d) => d.block), [null, null, null]);
});

test('expired wins over ended', () => {
  const [first] = sorted(oneMedicine({ days: null }, { document_type: 'medicine_bag', use_before: '2026-09-30' }), []);
  assert.equal(first.lastDay, '2026-09-30');              // ended too
  assert.equal(first.block, 'expired');
});

test('an old stored draft', () => {
  // A one-medicine paper with a past date, stored before document_type, fill_by and med_use_before existed.
  const old: Partial<ScanResult> = oneMedicine({}, { use_before: '2026-09-30' });
  delete old.document_type;
  const result = old as ScanResult;
  assert.doesNotThrow(() => sorted(result));
  assert.equal(sorted(result)[0].block, null);
});

test('sorting twice changes nothing', () => {
  const cases: [ScanResult, ActiveMedicine[]][] = [
    [current(), [inList()]], [current(), [inList(), inList({ id: 6 })]],
    [current({ medications: [medicine({}), medicine({})] }), []],
    [oneMedicine({ med_use_before: '2026-09-30' }), []], [oneMedicine({ days: null }), [inList()]],
    [current(), [inList({ prescription_meta: { date_dispensed: '2026-10-03', course_end: '2026-10-07' } })]],
  ];
  for (const [result, medicines] of cases) {
    const once = sortDrafts(draftsOf(result), medicines, result, TODAY);
    assert.deepEqual(sortDrafts(once, medicines, result, TODAY), once);
  }
});

test('a ticked renewal stays ticked', () => {
  const result = current();
  const [first, ...rest] = sorted(result);
  const ticked: MedicineDraft[] = [{ ...first, include: true }, ...rest];
  assert.equal(sortDrafts(ticked, [inList()], result, TODAY)[0].include, true);
});

test("the renewal's payload", () => {
  const result = current();
  const body = renewalPayload(sorted(result)[0], result);
  assert.equal(body.use_before, '2026-10-12');
  assert.equal(body.pills_remaining, 15);
  assert.equal(body.prescription_meta.course_end, '2026-10-12');
  assert.equal(body.prescription_meta.date_dispensed, '2026-10-03');
});

// ── fix round 1 ──

test('stored medicine data as the server gives it: JSON text, wrong kinds of values', () => {
  const asText = inList({ schedule_time: JSON.stringify(IN_LIST.schedule_time) as never,
    prescription_meta: JSON.stringify(IN_LIST.prescription_meta) as never });
  assert.deepEqual(sorted(current(), [asText]), sorted(current()));      // the same as with objects
  const broken = inList({ prescription_meta: '[{}]' as never, schedule_time: 'not json' as never });
  assert.doesNotThrow(() => sorted(current(), [broken]));
  assert.equal(sorted(current(), [broken])[0].kind, 'renew_check');
  const odd = inList({ schedule_time: { ...SIX(['morning', 'noon', 'night']), custom_times: [9, '10:00'] as never } });
  assert.deepEqual(activeMedicineOf(odd).schedule_time?.custom_times, ['10:00']);
  assert.equal(sorted(current(), [odd])[0].kind, 'renew_check');
  assert.deepEqual(activeMedicineOf({ id: 1, name: 'X', dosage: 5, dose_form: 'pill', units_per_dose: '2',
    use_before: 20261007, pills_remaining: Infinity, schedule_time: '[1]', prescription_meta: null,
    min_interval_minutes: '240', max_daily_doses: NaN }),
  { id: 1, name: 'X', dosage: null, dose_form: null, units_per_dose: null, use_before: null, pills_remaining: 0,
    schedule_time: null, prescription_meta: null, min_interval_minutes: null, max_daily_doses: null });
  assert.deepEqual([activeMedicineOf({ min_interval_minutes: 240, max_daily_doses: 3 })]
    .map((m) => [m.min_interval_minutes, m.max_daily_doses]), [[240, 3]]);
});

test('strengths keep their decimal point', () => {
  assert.equal(sameStrength('2.5mg', '25mg'), 'different');
  assert.equal(sameStrength('500 mg', '500MG'), 'same');
  assert.equal(sorted(oneMedicine({ dosage: '2.5mg' }), [inList({ dosage: '25mg' })])[0].kind, 'renew_check');
  const twoLines = sorted(current({ medications: [medicine({ dosage: '2.5mg' }), medicine({ dosage: '25mg' })] }), []);
  assert.deepEqual(twoLines.map((d) => d.kind), ['new', 'new']);
});

test('a medicine taken on some days of the week is never a plain renewal', () => {
  const sundays = inList({ schedule_time: { ...SIX(['morning', 'noon', 'night']), weekdays: [7] } });
  const [first] = sorted(current(), [sundays]);
  assert.equal(sameWay(first, sundays), 'changed');
  assert.equal(first.kind, 'renew_check');
  const everyDay = inList({ schedule_time: { ...SIX(['morning', 'noon', 'night']), weekdays: [7, 1, 2, 3, 4, 5, 6] } });
  assert.equal(sorted(current(), [everyDay])[0].kind, 'renew');
});

test("the paper's date blocks only the paper's one medicine", () => {
  // A two-medicine bag after a partial save: the stored result holds the one left, and keeps the paper's count.
  const cut = (changes: Partial<ScanResult>) =>
    current({ medications: [drops], document_type: 'medicine_bag', use_before: '2026-09-30', ...changes });
  assert.equal(sorted(cut({ medicine_count: 2 }), [])[0].block, null);
  assert.equal(sorted(cut({}), [])[0].block, 'expired');                 // stored before the count: not known
  // A card added by hand on a one-medicine bag.
  const bag = oneMedicine({}, { document_type: 'medicine_bag', use_before: '2026-09-30' });
  const byHand = draftFrom(medicine({ med_name: 'BY HAND' }), bag, TODAY);
  const [, added] = sortDrafts([...draftsOf(bag), byHand], [], bag, TODAY);
  assert.equal(added.block, null);
});

test('a renewed medicine whose last day has passed starts a course from the new bag', () => {
  const stale = inList({ use_before: '2026-09-30', prescription_meta: { date_dispensed: '2026-09-28' } });
  let [first] = sorted(current(), [stale]);
  assert.equal(first.kind, 'renew');
  assert.equal(first.renewal?.newLastDay, '2026-10-07');
  assert.equal(first.block, null);
  [first] = sorted(oneMedicine({ days: null }), [stale]);
  assert.equal(first.kind, 'renew_check');
  assert.equal(first.renewal?.newLastDay, '');
  assert.equal(first.block, 'ended');                     // the old last day stays in force, and it has passed
  [first] = sorted(current(), [inList({ use_before: '2027-03-31', prescription_meta: { date_dispensed: '2026-09-28' } })]);
  assert.equal(first.kind, 'renew');
  assert.equal(first.renewal?.newLastDay, '');
  assert.equal(first.block, null);
});

test('a last day from the days is a course end even on the printed date', () => {
  const result = oneMedicine({}, { use_before: '2026-10-07' });
  const body = medicationPayload(draftsOf(result)[0], result);
  assert.equal(body.use_before, '2026-10-07');
  assert.equal(body.prescription_meta.course_end, '2026-10-07');
});

test('saved cards are left alone, and still count as earlier lines', () => {
  const result = current({ medications: [medicine({}), medicine({})] });
  const [first, second] = draftsOf(result);
  const saved = { ...first, status: 'saved' as const };
  const [savedAfter, secondAfter] = sortDrafts([saved, second], [inList()], result, TODAY);
  assert.deepEqual(savedAfter, saved);
  assert.equal(secondAfter.kind, 'repeated');
});

test('a tick is consent for one medicine', () => {
  const medicines = [inList(), inList({ id: 6, name: 'Ferrous Capsules' })];
  const result = current();
  const [first, ...rest] = sortDrafts(draftsOf(result), medicines, result, TODAY);
  assert.equal(first.renewal?.medId, 5);
  const renamed = sortDrafts([{ ...first, include: true, name: 'Ferrous Capsules' }, ...rest], medicines, result, TODAY)[0];
  assert.equal(renamed.kind, 'renew');
  assert.equal(renamed.renewal?.medId, 6);
  assert.equal(renamed.include, false);
});

test("a renewal card's own last day is not judged", () => {
  // Dispensed 25 Sep for 7 days: the paper's last day (1 Oct) has passed, the renewal's (14 Oct) has not.
  const result = current({ date_dispensed: '2026-09-25', visit_date: '2026-09-25', medications: [medicine({ days: 7 })] });
  const [first] = sorted(result, [inList({ prescription_meta: { date_dispensed: '2026-09-20', course_end: '2026-10-07' } })]);
  assert.equal(first.kind, 'renew');
  assert.equal(first.renewal?.newLastDay, '2026-10-14');
  assert.equal(draftProblem(first, TODAY), 'lastDayPast');
  assert.equal(cardProblem(first, TODAY), null);
  assert.equal(cardProblem({ ...first, kind: 'new' }, TODAY), 'lastDayPast');
});

test('the block rule holds each of its conditions', () => {
  // A one-medicine receipt, and a two-medicine bag: the paper's past date blocks neither.
  assert.equal(sorted(oneMedicine({}, { use_before: '2026-09-30' }), [])[0].block, null);
  const twoBag = current({ medications: [medicine({}), drops], document_type: 'medicine_bag', use_before: '2026-09-30' });
  assert.deepEqual(sorted(twoBag, []).map((d) => d.block), [null, null]);
});

test('a medicine saved without dose times', () => {
  const noTimes = inList({ schedule_time: null });
  const [first] = sorted(current(), [noTimes]);
  assert.equal(sameWay(first, noTimes), 'changed');
  assert.equal(first.kind, 'renew_check');
  assert.doesNotThrow(() => sameWay(first, inList({ schedule_time: null, prescription_meta: null })));
});

const WAY_CHANGES: [string, ActiveMedicine][] = [
  ['the dose form', inList({ dose_form: 'liquid' })],
  ['the amount each time', inList({ units_per_dose: 2 })],
  ['as needed', inList({ prescription_meta: { ...IN_LIST.prescription_meta, as_needed: true } })],
  ['a meal mark', inList({ schedule_time: SIX(['morning', 'noon', 'night', 'after_meals']) })],
  ['the custom times', inList({ schedule_time: { ...SIX(['morning', 'noon', 'night']), custom_times: ['22:00'] } })],
];
for (const [what, changed] of WAY_CHANGES) {
  test(`a changed way of taking: ${what}`, () => {
    const [first] = sorted(current(), [changed]);
    assert.equal(sameWay(first, changed), 'changed');
    assert.equal(first.kind, 'renew_check');
  });
}

test('custom times are compared in any order', () => {
  const times = { ...SIX(['morning', 'noon', 'night']), custom_times: ['16:00', '06:00'] };
  const result = oneMedicine({ schedule_time: times });
  const [first] = sorted(result, [inList({ schedule_time: { ...times, custom_times: ['06:00', '16:00'] } })]);
  assert.equal(first.kind, 'renew');
});

test('a blocked renewal ticked by hand is unticked again', () => {
  const old = inList({ use_before: '2026-08-01', prescription_meta: { date_dispensed: '2026-07-01', course_end: '2026-08-01' } });
  const result = current({ date_dispensed: '2026-09-01', visit_date: '2026-09-01' });
  const [first, ...rest] = sorted(result, [old]);
  assert.equal(first.block, 'ended');
  const again = sortDrafts([{ ...first, include: true }, ...rest], [old], result, TODAY)[0];
  assert.equal(again.kind, first.kind);                   // not the kind change: the block
  assert.equal(again.include, false);
});

// ── fix round 2 ──

test("a renewal's printed date is no course end, though the card has days", () => {
  const result = current({ use_before: '2027-06-30' });
  for (const useBefore of ['2027-03-31', null]) {
    const [first] = sorted(result, [inList({ use_before: useBefore, prescription_meta: { date_dispensed: '2026-09-28' } })]);
    assert.equal(first.kind, 'renew');
    assert.equal(first.renewal?.newLastDay, '2027-06-30');
    assert.equal(first.renewal?.fromDays, false);
    const body = renewalPayload(first, result);
    assert.equal(body.use_before, '2027-06-30');
    assert.equal(body.prescription_meta.course_end, undefined);
  }
  // From the days it is a course end, also on the printed date.
  const fromDays = sorted(current())[0];
  assert.equal(fromDays.renewal?.fromDays, true);
  assert.equal(renewalPayload(fromDays, current()).prescription_meta.course_end, '2026-10-12');
});

test('a passed last day, no days: the new paper\'s printed date, else ended', () => {
  const stale = inList({ use_before: '2026-09-30', prescription_meta: { date_dispensed: '2026-09-28' } });
  const printed = oneMedicine({ days: null }, { use_before: '2027-06-30' });
  let [first] = sorted(printed, [stale]);
  assert.equal(first.kind, 'renew');
  assert.equal(first.renewal?.newLastDay, '2027-06-30');
  assert.equal(first.renewal?.fromDays, false);
  assert.equal(first.block, null);
  assert.equal(renewalPayload(first, printed).prescription_meta.course_end, undefined);
  [first] = sorted(oneMedicine({ days: null }, { use_before: 'N/A' }), [stale]);
  assert.equal(first.kind, 'renew_check');
  assert.equal(first.renewal?.newLastDay, '');
  assert.equal(first.block, 'ended');
});

test("the medicine's own use-before date comes first; the fill-by date is only kept", () => {
  const result = oneMedicine({ days: null, med_use_before: '2027-01-31' }, { use_before: '2027-03-31', fill_by: '2026-10-06' });
  assert.equal(useBeforeOf(result.medications![0], result), '2027-01-31');
  assert.equal(useBeforeOf(medicine({}), result), '2027-03-31');
  assert.equal(useBeforeOf(medicine({}), current()), '');
  const body = medicationPayload(draftFrom(result.medications![0], result, TODAY), result);
  assert.equal(body.use_before, '2027-01-31');
  assert.equal(body.prescription_meta.printed_use_before, '2027-01-31');
  assert.equal(body.prescription_meta.course_end, undefined);
  assert.equal(body.prescription_meta.fill_by, '2026-10-06');
});

// ── the final fix wave ──

test('R1: one name with the strength read on one line only counts as printed twice', () => {
  const result = current({ medications: [medicine({ dosage: '5mg' }), medicine({})] });
  const [first, second] = sorted(result, []);
  assert.deepEqual([first.kind, second.kind], ['new', 'repeated']);
  assert.equal(second.include, false);
  // The patient types the second line's own strength, another one: both are new medicines.
  const typed = sortDrafts([first, { ...second, dosage: '10mg' }], [], result, TODAY);
  assert.deepEqual(typed.map((d) => d.kind), ['new', 'new']);
  // Both strengths read and different: two medicines, as before.
  const two = sorted(current({ medications: [medicine({ dosage: '5mg' }), medicine({ dosage: '10mg' })] }), []);
  assert.deepEqual(two.map((d) => d.kind), ['new', 'new']);
});

test('R1 corrected: an unread strength never makes a read one repeated', () => {
  // '' is a strength the reader did not read; no medicine of the name in the list.
  const kinds = (...strengths: string[]) =>
    sorted(current({ medications: strengths.map((dosage) => medicine({ dosage: dosage || 'N/A' })) }), [])
      .map((d) => d.kind);
  assert.deepEqual(kinds('5mg', ''), ['new', 'repeated']);
  assert.deepEqual(kinds('', '5mg'), ['repeated', 'new']);
  assert.deepEqual(kinds('', ''), ['new', 'repeated']);
  assert.deepEqual(kinds('5mg', '', '10mg'), ['new', 'repeated', 'new']);
  assert.deepEqual(kinds('', '5mg', '10mg'), ['repeated', 'new', 'new']);
  assert.deepEqual(kinds('5mg', '10mg', ''), ['new', 'new', 'repeated']);
  assert.deepEqual(kinds('5mg', '5mg'), ['new', 'repeated']);
  assert.deepEqual(kinds('5mg', '10mg'), ['new', 'new']);
});

test('R2: a limit the paper states belongs to the way of taking', () => {
  // 一天3-4次 against a medicine with the default maximum: check first; the same maximum stored: plain.
  const range = oneMedicine({ times_per_day: 3, max_per_day: 4 });
  assert.equal(sameWay(sorted(range)[0], inList()), 'changed');
  assert.equal(sorted(range)[0].kind, 'renew_check');
  assert.equal(sorted(range, [inList({ max_daily_doses: 4 })])[0].kind, 'renew');
  // Every other day at a named time against a medicine taken daily at that time without the gap.
  const everyOtherDay = oneMedicine({ times_per_day: null, interval_hours: 48, schedule_time: SIX(['morning']) });
  const morning = (changes: Partial<ActiveMedicine> = {}) => inList({ schedule_time: SIX(['morning']), ...changes });
  assert.equal(sorted(everyOtherDay, [morning()])[0].kind, 'renew_check');
  assert.equal(sorted(everyOtherDay, [morning({ min_interval_minutes: 2760 })])[0].kind, 'renew');
  // A card that states no limit changes nothing here: a stored explicit limit stays a plain renewal.
  assert.equal(sorted(current(), [inList({ min_interval_minutes: 240, max_daily_doses: 3 })])[0].kind, 'renew');
});

test('a failed save says why in the page language, never the server text', () => {
  assert.equal(saveErrorKey(400, 'asyncpg.exceptions.DataError: invalid input'), 'scan.saveOneFailed');
  assert.equal(saveErrorKey(401, 'Not authenticated'), 'scan.notLoggedIn');
  assert.equal(saveErrorKey(403, 'consent_required'), 'scan.errors.consent_required');
  assert.equal(saveErrorKey(null, undefined), 'scan.saveOneFailed');
});

test('times a day and the slot boxes follow each other; meal marks stay', () => {
  let draft = draftFrom(medicine({ schedule_time: SIX(['morning', 'after_meals']), times_per_day: 1 }), scan(), TODAY);
  draft = withTimesPerDay(draft, '3');
  assert.deepEqual(draft.slots, SIX(['morning', 'noon', 'night', 'after_meals']));
  draft = withSlot(draft, 'noon', false);
  assert.equal(draft.timesPerDay, '2');
  draft = withSlot(draft, 'before_meals', true);
  assert.equal(draft.timesPerDay, '2');
  draft = withTimesPerDay(draft, '6');
  assert.deepEqual(draft.customTimes, ['16:00', '06:00']);
  draft = withoutCustomTime(draft, '06:00');
  assert.equal(draft.timesPerDay, '5');
  assert.deepEqual(slotsForCount(1).slots, { morning: true, noon: false, night: false, bedtime: false });
  assert.equal(withTimesPerDay(draft, '').timesPerDay, '');
});

test('changing the days moves the last day', () => {
  const draft = withDays(draftFrom(medicine({}), scan(), TODAY), '7', '2026-09-28');
  assert.equal(draft.lastDay, '2026-10-04');
  assert.equal(withDays(draft, 'x', '2026-09-28').lastDay, '2026-10-04');
});

test('problems keep a draft from being saved', () => {
  const draft = draftFrom(medicine({}), scan(), TODAY);
  assert.equal(draftProblem(draft), null);
  assert.equal(draftProblem({ ...draft, name: ' ' }), 'name');
  assert.equal(draftProblem({ ...draft, stock: '-1' }), 'stock');
  assert.equal(draftProblem({ ...draft, unitsPerDose: '0' }), 'unitsPerDose');
  assert.equal(draftProblem({ ...draft, days: '1.5' }), 'days');
  assert.equal(draftProblem({ ...draft, customTimes: ['06:00', '10:00', '14:00', '16:00', '18:00', '23:00'] }),
    'tooManyTimes');
});

test('only one tablet or capsule a dose can be recorded by the camera alone', () => {
  const capsule = draftFrom(medicine({}), scan(), TODAY);
  assert.equal(autoRecordable(capsule), true);
  assert.equal(autoRecordable({ ...capsule, unitsPerDose: '2' }), false);
  assert.equal(autoRecordable(draftFrom(drops, scan(), TODAY)), false);
});

test('the save payload fits the medication API', () => {
  const result = current();
  const body = medicationPayload(draftFrom(drops, result, TODAY), result);
  assert.equal(body.name, 'OTOMYX OTIC DROPS.');
  assert.equal(body.dose_form, 'other');                 // never auto-recorded
  assert.equal(body.units_per_dose, 1);
  assert.equal(body.pills_remaining, 10);
  assert.equal(body.total_pills, 10);
  assert.equal(body.use_before, '2026-10-07');
  assert.equal(body.dosage, null);
  assert.deepEqual(body.schedule_time, { ...SIX(['morning', 'night']), custom_times: [] });
  assert.equal(body.prescription_meta.pharmacy, '安心藥局');
  assert.equal(body.prescription_meta.hospital, undefined);
  assert.equal(body.prescription_meta.days, 5);
  // use_before ends the reminders; course_end marks it as the course's last day, not an expiry date.
  assert.equal(body.prescription_meta.course_end, '2026-10-07');
  assert.equal(body.prescription_meta.printed_use_before, undefined);
  assert.equal('max_daily_doses' in body, false);
  // Without days the last day is the printed use-before date: that one is an expiry, not a course end.
  const printed = current({ use_before: '2027-03-31' });
  const noDays = medicationPayload(draftFrom(medicine({ days: null }), printed, TODAY), printed);
  assert.equal(noDays.use_before, '2027-03-31');
  assert.equal(noDays.prescription_meta.course_end, undefined);
  assert.equal(noDays.prescription_meta.printed_use_before, '2027-03-31');
});

test('an unscheduled medicine saves without a schedule; an as-needed one keeps its daily maximum', () => {
  const result = current();
  const none = draftFrom(medicine({ schedule_time: SIX([]), times_per_day: null }), result, TODAY);
  assert.equal(medicationPayload(none, result).schedule_time, null);
  const prn = draftFrom(medicine({ schedule_time: SIX([]), times_per_day: 3, as_needed: true, interval_hours: 6 }),
    result, TODAY);
  const body = medicationPayload(prn, result);
  assert.equal(body.schedule_time, null);
  assert.equal(body.max_daily_doses, 3);
  assert.equal(body.min_interval_minutes, 360);
});

test('the golden file matches scan.ts', () => {
  // tests/scan_parity.json holds app/services/scan_rules.py equal to scan.ts. If this fails after a change to
  // scan.ts, run `node --experimental-strip-types tests/scan_parity.gen.ts` and port the change to scan_rules.py.
  const { cases } = JSON.parse(readFileSync(GOLDEN_FILE, 'utf-8')) as { cases: (ParityCase & { expected: unknown })[] };
  assert.ok(cases.length > 0);
  for (const c of cases) assert.deepEqual(expectedOf(c), c.expected, c.name);
});
