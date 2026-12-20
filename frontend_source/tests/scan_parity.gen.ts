// The golden file that holds app/services/scan_rules.py equal to lib/scan.ts. Regenerate after any change to scan.ts:
//   node --experimental-strip-types tests/scan_parity.gen.ts
// It writes ../tests/scan_parity.json (the repo's tests folder), read by tests/test_scan_rules.py and by
// 'the golden file matches scan.ts' in scan.unit.ts. Fixtures as in scan.unit.ts (made-up names and numbers).
import { writeFileSync } from 'node:fs';
import {
  cardProblem, draftFrom, medicationPayload, medicinesOf, renewalPayload, sortDrafts,
} from '../src/lib/scan.ts';
import type { ActiveMedicine, MedicineDraft, ScanResult, ScannedMedicine } from '../src/lib/scan.ts';

export const GOLDEN_FILE = new URL('../../tests/scan_parity.json', import.meta.url);

/**
 * One case: a paper read on `today` against the patient's medicines. `edits` are what the patient changes on the
 * cards after the first sort (by index), before the cards are sorted again (`resorted`).
 */
export interface ParityCase {
  name: string; today: string; result: ScanResult; active_medicines: ActiveMedicine[];
  edits?: Partial<MedicineDraft>[];
}

const json = <T>(value: T): T => JSON.parse(JSON.stringify(value));
const withoutSource = ({ source: _source, ...rest }: MedicineDraft) => rest;

/**
 * What scan.ts makes of one case, as JSON: the sorted drafts (without `source`), their problems, their payloads,
 * the renewal payloads, and the drafts sorted again after the edits.
 */
export function expectedOf({ today, result, active_medicines, edits }: ParityCase) {
  const fresh = medicinesOf(result).map((med) => draftFrom(med, result, today));
  const drafts = sortDrafts(fresh, active_medicines, result, today);
  const edited = drafts.map((draft, index) => ({ ...draft, ...(edits?.[index] ?? {}) }));
  return json({
    drafts: drafts.map(withoutSource),
    problems: drafts.map((draft) => cardProblem(draft, today)),
    payloads: drafts.map((draft) => medicationPayload(draft, result)),
    renewals: drafts.map((d) => (d.kind === 'renew' || d.kind === 'renew_check') && d.renewal ? renewalPayload(d, result) : null),
    resorted: sortDrafts(edited, active_medicines, result, today).map(withoutSource),
  });
}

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
const current = (changes: Partial<ScanResult> = {}) =>
  scan({ date_dispensed: '2026-10-03', visit_date: '2026-10-03', ...changes });

/** A copy without the given keys (an older server's answer has no `stock`; a medicine may have no `form`). */
const without = (med: ScannedMedicine, ...keys: (keyof ScannedMedicine)[]) => {
  const copy: Partial<ScannedMedicine> = { ...med };
  for (const key of keys) delete copy[key];
  return copy as ScannedMedicine;
};

const withMeds = (meds: ScannedMedicine[], changes: Partial<ScanResult> = {}) => current({ medications: meds, ...changes });

/** Medicines known only by name (the cases from before kinds): ids from 1, nothing else known. */
const named = (...names: string[]): ActiveMedicine[] => names.map((name, index) => ({
  id: index + 1, name, dosage: null, dose_form: null, units_per_dose: null, schedule_time: null, use_before: null,
  pills_remaining: 0, prescription_meta: null, min_interval_minutes: null, max_daily_doses: null,
}));

// The kinds, blocks and renewals (scan.unit.ts has one test for each): the patient's list holds this medicine,
// dispensed 28 Sep, its course ending 7 Oct, unless a case says otherwise.
const IN_LIST: ActiveMedicine = {
  id: 5, name: 'Vitacobal Capsules 0', dosage: null, dose_form: 'solid_oral', units_per_dose: 1,
  schedule_time: SIX(['morning', 'noon', 'night']), use_before: '2026-10-07', pills_remaining: 6,
  prescription_meta: { date_dispensed: '2026-09-28', course_end: '2026-10-07' },
  min_interval_minutes: null, max_daily_doses: null,
};
const inList = (changes: Partial<ActiveMedicine> = {}): ActiveMedicine => ({ ...IN_LIST, ...changes });
const oneMedicine = (changes: Partial<ScannedMedicine> = {}, paper: Partial<ScanResult> = {}) =>
  current({ medications: [medicine(changes)], ...paper });
const noDocumentType = (paper: ScanResult = current()) => {
  const old: Partial<ScanResult> = paper;
  delete old.document_type;
  return old as ScanResult;
};
/** A two-medicine bag with a past date, cut down to the medicine left after a partial save. */
const cutBag = (changes: Partial<ScanResult> = {}) =>
  current({ medications: [drops], document_type: 'medicine_bag', use_before: '2026-09-30', ...changes });
const OLD_COURSE: Partial<ActiveMedicine> = {
  use_before: '2026-08-01', prescription_meta: { date_dispensed: '2026-07-01', course_end: '2026-08-01' },
};

export const CASES: ParityCase[] = [
  { name: 'receipt dispensed 28 Sep: every course ended', today: TODAY, result: scan(), active_medicines: [] },
  { name: 'receipt dispensed 3 Oct: every course runs', today: TODAY, result: current(), active_medicines: [] },
  { name: 'an older server answer: the top level is the one medicine', today: TODAY,
    result: current({ medications: undefined }), active_medicines: [] },
  { name: 'as needed: a 3-4 range, every 6 hours; without a maximum or interval; 1.33 hours', today: TODAY,
    result: withMeds([
      medicine({ schedule_time: SIX([]), times_per_day: 3, max_per_day: 4, as_needed: true, interval_hours: 6 }),
      medicine({ med_name: 'PRN PLAIN', schedule_time: SIX([]), times_per_day: null, as_needed: true }),
      medicine({ med_name: 'PRN ODD', schedule_time: SIX(['bedtime']), times_per_day: 2, as_needed: true,
        interval_hours: 1.33 }),
      medicine({ med_name: 'PRN TOO MANY', schedule_time: SIX([]), max_per_day: 30, as_needed: true }),
    ]), active_medicines: [] },
  { name: 'scheduled: a 3-4 range; every other day (interval 48) in the morning', today: TODAY,
    result: withMeds([
      medicine({ times_per_day: 3, max_per_day: 4 }),
      medicine({ med_name: 'QOD', times_per_day: null, interval_hours: 48, schedule_time: SIX(['morning']) }),
    ]), active_medicines: [] },
  { name: 'stock absent vs stock null, form absent vs form null', today: TODAY,
    result: withMeds([
      without(medicine({}), 'stock'), without(drops, 'stock'), medicine({ stock: null }), { ...drops, stock: null },
      without(medicine({ med_name: 'NO FORM' }), 'form'), medicine({ med_name: 'NULL FORM', form: null as never }),
    ]), active_medicines: [] },
  { name: 'half rounding: stock 2.5, units 1.005; stock 0.125, units 2.675', today: TODAY,
    result: withMeds([
      medicine({ stock: 2.5, units_per_dose: 1.005 }),
      medicine({ med_name: 'EIGHTHS', stock: 0.125, units_per_dose: 0.0625 }),
      medicine({ med_name: 'LIQUID', dose_form: 'liquid', stock: 12.5, units_per_dose: 2.675 }),
    ]), active_medicines: [] },
  { name: 'duplicates: dots, case, full-width, middle dots, a BOM, and an empty name', today: TODAY,
    result: withMeds([
      medicine({ med_name: 'Gastro F.C. tablets' }), medicine({ med_name: 'ＧＡＳＴＲＯ\u3000ＦＣ' }),
      medicine({ med_name: 'Vita·Cobal' }), medicine({ med_name: 'N/A' }), drops,
    ]), active_medicines: named('GASTRO FC TABLETS', 'gastro f.c.', 'VITA・COBAL\ufeff', '', 'Something else') },
  { name: 'no slots and no meal marks: no schedule; the printed count falls through', today: TODAY,
    result: withMeds([
      medicine({ schedule_time: SIX([]), times_per_day: null }),
      medicine({ med_name: 'COUNT ONLY', schedule_time: SIX([]), times_per_day: 2 }),
      medicine({ med_name: 'MEALS ONLY', schedule_time: SIX(['after_meals']), times_per_day: null }),
      medicine({ med_name: 'NO SCHEDULE', schedule_time: null as never }),
    ]), active_medicines: [] },
  { name: 'days 0 and null: the printed use-before date', today: TODAY,
    result: withMeds([medicine({ days: 0 }), medicine({ med_name: 'NULL DAYS', days: null })],
      { use_before: '2027-03-31' }), active_medicines: [] },
  { name: 'dispensed 2026-02-30: JS rolls it over', today: '2026-03-01',
    result: withMeds([medicine({})], { date_dispensed: '2026-02-30', visit_date: 'N/A' }), active_medicines: [] },
  { name: 'dispensed 2026-13-01: JS rolls it over', today: '2026-12-20',
    result: withMeds([medicine({})], { date_dispensed: '2026-13-01', visit_date: 'N/A' }), active_medicines: [] },
  { name: 'use_before N/A, no days, a bad dispensing date: the visit date; untrimmed fields', today: TODAY,
    result: withMeds([
      medicine({ days: null, dosage: ' 500mg ', instructions: '  一天3次  ', warning: ' 飯後 ' }),
    ], { use_before: 'N/A', date_dispensed: '2026/10/03', visit_date: '2026-10-03', hospital: '  台大醫院 ',
      prescription_no: ' ', physician: '' }), active_medicines: [] },
  { name: 'six times a day with custom times; nine is too many', today: TODAY,
    result: withMeds([
      medicine({ times_per_day: 6, schedule_time: {
        ...SIX(['morning', 'noon', 'night', 'bedtime']), custom_times: ['16:00', '06:00', 'bad', '6:00'] } }),
      medicine({ med_name: 'NINE', times_per_day: 9, schedule_time: {
        ...SIX(['morning', 'noon', 'night', 'bedtime']),
        custom_times: ['16:00', '06:00', '10:00', '14:00', '23:00'] } }),
    ]), active_medicines: [] },
  { name: 'problems: units 0, stock too big, days too many, days 1.5', today: TODAY,
    result: withMeds([
      medicine({ units_per_dose: 0 }), medicine({ stock: 2_000_000 }), medicine({ days: 400 }),
      medicine({ days: 1.5 }),
    ]), active_medicines: [] },
  { name: 'renew: a newer bag, days after the old last day', today: TODAY, result: current(),
    active_medicines: [inList()] },
  { name: 'renew: an old course that is over starts on the dispensing date', today: TODAY, result: current(),
    active_medicines: [inList({ use_before: '2026-09-30',
      prescription_meta: { date_dispensed: '2026-09-28', course_end: '2026-09-30' } })] },
  { name: 'same bag: the same dispensing date', today: TODAY, result: current(),
    active_medicines: [inList({ prescription_meta: { date_dispensed: '2026-10-03', course_end: '2026-10-07' } })] },
  { name: 'renew_check: a visit date never decides', today: TODAY,
    result: current({ date_dispensed: 'N/A', visit_date: '2026-10-03' }), active_medicines: [inList()] },
  { name: 'renew_check: a medicine added by hand', today: TODAY, result: current(),
    active_medicines: [inList({ prescription_meta: null, schedule_time: null })] },
  { name: 'renew_check: a changed dose time', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: SIX(['morning', 'night']) })] },
  { name: 'renew_check: a strength on one side only', today: TODAY, result: oneMedicine({ dosage: '500mg' }),
    active_medicines: [inList()] },
  { name: 'renew_check: two medicines with the name, then the patient picks the second', today: TODAY,
    result: current(), active_medicines: [inList(), inList({ id: 6 })], edits: [{ targetId: 6 }] },
  { name: 'renew: no course end, pills only', today: TODAY, result: current(),
    active_medicines: [inList({ use_before: null, prescription_meta: { date_dispensed: '2026-09-28' } })] },
  { name: 'renew_check: a course end and unreadable days', today: TODAY, result: oneMedicine({ days: null }),
    active_medicines: [inList()] },
  { name: 'renew, ended: a renewal that ends in the past', today: TODAY,
    result: current({ date_dispensed: '2026-09-01', visit_date: '2026-09-01' }),
    active_medicines: [inList({ use_before: '2026-08-01',
      prescription_meta: { date_dispensed: '2026-07-01', course_end: '2026-08-01' } })] },
  { name: 'repeated: twice on one photo', today: TODAY,
    result: current({ medications: [medicine({}), medicine({})] }), active_medicines: [] },
  { name: 'new, ended: a new medicine whose course ended', today: TODAY,
    result: current({ date_dispensed: '2026-09-20', visit_date: '2026-09-20' }), active_medicines: [] },
  { name: "expired: the medicine's own date has passed", today: TODAY,
    result: oneMedicine({ med_use_before: '2026-09-30' }), active_medicines: [] },
  { name: "expired: a bag with one medicine, the paper's date blocks", today: TODAY,
    result: oneMedicine({}, { document_type: 'medicine_bag', use_before: '2026-09-30' }), active_medicines: [] },
  { name: "a receipt's date never blocks", today: TODAY, result: current({ use_before: '2026-09-30' }),
    active_medicines: [inList()] },
  { name: 'expired wins over ended', today: TODAY,
    result: oneMedicine({ days: null }, { document_type: 'medicine_bag', use_before: '2026-09-30' }),
    active_medicines: [] },
  { name: 'an old stored draft: no fill_by, document_type or med_use_before', today: TODAY,
    result: noDocumentType(), active_medicines: [inList()] },
  { name: 'sorting twice changes nothing', today: TODAY, result: current(), active_medicines: [inList()], edits: [] },
  { name: 'a ticked renewal stays ticked', today: TODAY, result: current(), active_medicines: [inList()],
    edits: [{ include: true }] },
  { name: "the renewal's payload keeps the fill-by date apart", today: TODAY,
    result: current({ fill_by: '2026-10-06', use_before: '2027-03-31' }), active_medicines: [inList()] },
  // Fix round 1.
  { name: 'A: both JSON columns as text, as the server gives them', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: JSON.stringify(IN_LIST.schedule_time) as never,
      prescription_meta: JSON.stringify(IN_LIST.prescription_meta) as never })] },
  { name: "A: prescription_meta '[{}]' and schedule_time 'not json'", today: TODAY, result: current(),
    active_medicines: [inList({ prescription_meta: '[{}]' as never, schedule_time: 'not json' as never })] },
  { name: 'A: custom times that are not HH:MM texts', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: { ...SIX(['morning', 'noon', 'night']), custom_times: [9, '10:00'] as never } })] },
  { name: 'A: wrong kinds of values in a row', today: TODAY, result: current(),
    active_medicines: [inList({ dosage: 5 as never, dose_form: 'pill' as never, units_per_dose: '1' as never,
      use_before: 20261007 as never, pills_remaining: 'six' as never })] },
  { name: 'B: 2.5mg on the paper, 25mg in the list', today: TODAY, result: oneMedicine({ dosage: '2.5mg' }),
    active_medicines: [inList({ dosage: '25mg' })] },
  { name: 'B: 2.5mg and 25mg on one photo are two medicines', today: TODAY,
    result: current({ medications: [medicine({ dosage: '2.5mg' }), medicine({ dosage: '25mg' })] }), active_medicines: [] },
  { name: 'C: a Sundays-only medicine and a newer bag', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: { ...SIX(['morning', 'noon', 'night']), weekdays: [7] } })] },
  { name: 'C: every weekday listed is every day', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: { ...SIX(['morning', 'noon', 'night']), weekdays: [7, 1, 2, 3, 4, 5, 6] } })] },
  { name: 'D: a two-medicine bag cut to one, with the paper count', today: TODAY, result: cutBag({ medicine_count: 2 }),
    active_medicines: [] },
  { name: 'D: a two-medicine bag cut to one, stored before the count', today: TODAY, result: cutBag(),
    active_medicines: [] },
  { name: 'E: a passed last day without a course end starts a course', today: TODAY, result: current(),
    active_medicines: [inList({ use_before: '2026-09-30', prescription_meta: { date_dispensed: '2026-09-28' } })] },
  { name: 'E: a passed last day and unreadable days stay ended', today: TODAY, result: oneMedicine({ days: null }),
    active_medicines: [inList({ use_before: '2026-09-30', prescription_meta: { date_dispensed: '2026-09-28' } })] },
  { name: 'E: a future printed date without a course end: pills only', today: TODAY, result: current(),
    active_medicines: [inList({ use_before: '2027-03-31', prescription_meta: { date_dispensed: '2026-09-28' } })] },
  { name: 'F: a last day from the days on the printed date is a course end', today: TODAY,
    result: oneMedicine({}, { use_before: '2026-10-07' }), active_medicines: [] },
  // Saved as a new medicine, which is now in the list: sorted again it would become an unticked renewal.
  { name: 'G: a saved card is left alone and still counts as an earlier line', today: TODAY,
    result: current({ medications: [medicine({}), medicine({})] }), active_medicines: [inList()],
    edits: [{ status: 'saved', include: true, kind: 'new', block: null, matchIds: [], renewal: null }] },
  { name: 'H: a ticked renewal renamed to another medicine of the list', today: TODAY, result: current(),
    active_medicines: [inList(), inList({ id: 6, name: 'Ferrous Capsules' })],
    edits: [{ include: true, name: 'Ferrous Capsules' }] },
  { name: "I: a renewal card's own past last day is not its problem", today: TODAY,
    result: current({ date_dispensed: '2026-09-25', visit_date: '2026-09-25', medications: [medicine({ days: 7 })] }),
    active_medicines: [inList({ prescription_meta: { date_dispensed: '2026-09-20', course_end: '2026-10-07' } })] },
  { name: 'J: a one-medicine receipt with a past date', today: TODAY, result: oneMedicine({}, { use_before: '2026-09-30' }),
    active_medicines: [] },
  { name: 'J: a two-medicine bag with a past date', today: TODAY,
    result: current({ medications: [medicine({}), drops], document_type: 'medicine_bag', use_before: '2026-09-30' }),
    active_medicines: [] },
  { name: 'J: an old one-medicine paper with a past date and no document type', today: TODAY,
    result: noDocumentType(oneMedicine({}, { use_before: '2026-09-30' })), active_medicines: [] },
  { name: 'J: a medicine saved without dose times', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: null })] },
  { name: 'J: changed dose form', today: TODAY, result: current(), active_medicines: [inList({ dose_form: 'liquid' })] },
  { name: 'J: changed amount each time', today: TODAY, result: current(), active_medicines: [inList({ units_per_dose: 2 })] },
  { name: 'J: changed as needed', today: TODAY, result: current(),
    active_medicines: [inList({ prescription_meta: { ...IN_LIST.prescription_meta, as_needed: true } })] },
  { name: 'J: changed meal mark', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: SIX(['morning', 'noon', 'night', 'after_meals']) })] },
  { name: 'J: changed custom times', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: { ...SIX(['morning', 'noon', 'night']), custom_times: ['22:00'] } })] },
  { name: 'J: custom times in another order are the same', today: TODAY,
    result: oneMedicine({ schedule_time: { ...SIX(['morning', 'noon', 'night']), custom_times: ['16:00', '06:00'] } }),
    active_medicines: [inList({ schedule_time: { ...SIX(['morning', 'noon', 'night']), custom_times: ['06:00', '16:00'] } })] },
  { name: 'J: a blocked renewal ticked by hand is unticked again', today: TODAY,
    result: current({ date_dispensed: '2026-09-01', visit_date: '2026-09-01' }), active_medicines: [inList(OLD_COURSE)],
    edits: [{ include: true }] },
  // Fix round 2.
  { name: "round 2: a renewal's printed date is no course end, though the card has days", today: TODAY,
    result: current({ use_before: '2027-06-30' }),
    active_medicines: [inList({ use_before: '2027-03-31', prescription_meta: { date_dispensed: '2026-09-28' } })] },
  { name: "round 2: a passed last day, no days: the new paper's printed date", today: TODAY,
    result: oneMedicine({ days: null }, { use_before: '2027-06-30' }),
    active_medicines: [inList({ use_before: '2026-09-30', prescription_meta: { date_dispensed: '2026-09-28' } })] },
  { name: 'round 2: a passed last day, no days, no printed date: ended', today: TODAY,
    result: oneMedicine({ days: null }, { use_before: 'N/A' }),
    active_medicines: [inList({ use_before: '2026-09-30', prescription_meta: { date_dispensed: '2026-09-28' } })] },
  // The final fix wave.
  { name: 'R1: one name, the strength read on one line only, then the second gets its own', today: TODAY,
    result: current({ medications: [medicine({ dosage: '5mg' }), medicine({})] }), active_medicines: [],
    edits: [{}, { dosage: '10mg' }] },
  { name: 'R1: one name, the strength read on the second line only', today: TODAY,
    result: current({ medications: [medicine({}), medicine({ dosage: '5mg' })] }), active_medicines: [] },
  { name: 'R1: 5mg and 10mg on one photo are two medicines', today: TODAY,
    result: current({ medications: [medicine({ dosage: '5mg' }), medicine({ dosage: '10mg' })] }), active_medicines: [] },
  { name: 'R1 corrected: 5mg, unread, 10mg', today: TODAY, active_medicines: [],
    result: current({ medications: [medicine({ dosage: '5mg' }), medicine({}), medicine({ dosage: '10mg' })] }) },
  { name: 'R1 corrected: unread, 5mg, 10mg', today: TODAY, active_medicines: [],
    result: current({ medications: [medicine({}), medicine({ dosage: '5mg' }), medicine({ dosage: '10mg' })] }) },
  { name: 'R1 corrected: 5mg, 10mg, unread', today: TODAY, active_medicines: [],
    result: current({ medications: [medicine({ dosage: '5mg' }), medicine({ dosage: '10mg' }), medicine({})] }) },
  { name: 'R1 corrected: unread twice', today: TODAY, active_medicines: [],
    result: current({ medications: [medicine({}), medicine({})] }) },
  { name: 'R1 corrected: 5mg twice', today: TODAY, active_medicines: [],
    result: current({ medications: [medicine({ dosage: '5mg' }), medicine({ dosage: '5mg' })] }) },
  { name: 'R2: a printed range against a stored default', today: TODAY,
    result: oneMedicine({ times_per_day: 3, max_per_day: 4 }), active_medicines: [inList()] },
  { name: 'R2: the printed range stored already', today: TODAY,
    result: oneMedicine({ times_per_day: 3, max_per_day: 4 }), active_medicines: [inList({ max_daily_doses: 4 })] },
  { name: 'R2: every other day at a named time against a medicine without that gap', today: TODAY,
    result: oneMedicine({ times_per_day: null, interval_hours: 48, schedule_time: SIX(['morning']) }),
    active_medicines: [inList({ schedule_time: SIX(['morning']) })] },
  { name: 'R2: every other day stored already', today: TODAY,
    result: oneMedicine({ times_per_day: null, interval_hours: 48, schedule_time: SIX(['morning']) }),
    active_medicines: [inList({ schedule_time: SIX(['morning']), min_interval_minutes: 2760 })] },
  { name: 'R2: a card with no limit against stored explicit ones stays a plain renewal', today: TODAY,
    result: current(), active_medicines: [inList({ min_interval_minutes: 240, max_daily_doses: 3 })] },
  { name: 'R2: an as-needed card, its maximum against another stored one', today: TODAY,
    result: oneMedicine({ schedule_time: SIX([]), times_per_day: 3, max_per_day: 4, as_needed: true, interval_hours: 6 }),
    active_medicines: [inList({ schedule_time: SIX([]), max_daily_doses: 3, min_interval_minutes: 360,
      prescription_meta: { date_dispensed: '2026-09-28', as_needed: true } })] },
  { name: 'R2: an as-needed card with the stored limits', today: TODAY,
    result: oneMedicine({ schedule_time: SIX([]), times_per_day: 3, max_per_day: 4, as_needed: true, interval_hours: 6 }),
    active_medicines: [inList({ schedule_time: SIX([]), max_daily_doses: 4, min_interval_minutes: 360,
      prescription_meta: { date_dispensed: '2026-09-28', as_needed: true } })] },
  { name: 'R2: limits stored as text or not finite are no limits', today: TODAY,
    result: oneMedicine({ times_per_day: 3, max_per_day: 4 }),
    active_medicines: [inList({ max_daily_doses: '4' as never, min_interval_minutes: true as never })] },
  // 20 Dec 2026: a bag names a part of the day; the patient may have set its clock time (breakfast at 7).
  { name: 'own times: the morning at seven is still the morning of the bag', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: { ...SIX(['noon', 'night']), custom_times: ['07:00'] } })] },
  { name: 'own times: every part of the day changed, and another amount', today: TODAY, result: current(),
    active_medicines: [inList({ units_per_dose: 2, schedule_time: { ...SIX([]), custom_times: ['07:00', '11:30', '18:30'] } })] },
  { name: 'own times: bedtime added on the card keeps the morning at seven', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: { ...SIX(['noon', 'night']), custom_times: ['07:00'] } })],
    edits: [{ slots: SIX(['morning', 'noon', 'night', 'bedtime']) as MedicineDraft['slots'] }] },
  { name: 'own times: two morning times in the list, one on the bag', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: { ...SIX(['noon', 'night']), custom_times: ['06:00', '10:00'] } })] },
  { name: 'own times: a time the bag has already is not used twice', today: TODAY,
    result: oneMedicine({ times_per_day: 6, schedule_time: { ...SIX(['morning', 'noon', 'night', 'bedtime']), custom_times: ['16:00', '06:00'] } }),
    active_medicines: [inList({ schedule_time: { ...SIX(['noon', 'night', 'bedtime']), custom_times: ['06:00', '16:00'] } })] },
  { name: 'own times: an afternoon and a night time have no part of the day on a bag', today: TODAY, result: current(),
    active_medicines: [inList({ schedule_time: { ...SIX(['morning', 'noon']), custom_times: ['03:00', '15:00'] } })] },
];

if (import.meta.main) {
  const cases = CASES.map((c) => {
    const input = json(c);
    return { ...input, expected: expectedOf(input) };
  });
  writeFileSync(GOLDEN_FILE, `${JSON.stringify({ cases }, null, 2)}\n`);
  console.log(`wrote ${cases.length} cases to ${GOLDEN_FILE.pathname}`);
}
