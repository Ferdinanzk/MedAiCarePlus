// scan.ts — what the Scan page does with an OCR result: one editable draft per medicine on the paper, and the
// medication-create payload for each one the user keeps. Pure functions (no i18n, no fetch), so
// tests/scan.unit.ts runs them with `node --experimental-strip-types --test tests/scan.unit.ts`.

import { atOwnTimes, clockTimes } from './when-taken.ts';

export type DoseForm = 'solid_oral' | 'liquid' | 'inhaler' | 'injection' | 'topical' | 'other';
export const DOSE_FORMS: DoseForm[] = ['solid_oral', 'liquid', 'inhaler', 'injection', 'topical', 'other'];

export type TimeSlot = 'morning' | 'noon' | 'night' | 'bedtime';
export type MealSlot = 'before_meals' | 'after_meals';
export type Slot = TimeSlot | MealSlot;
export const TIME_SLOTS: TimeSlot[] = ['morning', 'noon', 'night', 'bedtime'];
export const MEAL_SLOTS: MealSlot[] = ['before_meals', 'after_meals'];
export const SLOTS: Slot[] = [...TIME_SLOTS, ...MEAL_SLOTS];
/** The most dose times a day taken from a scanned paper; a medicine typed in by hand may have more (Medications.tsx). */
export const MAX_TIMES = 8;
// Same as the server's ocr_parsing.slots_for_count: 1 morning, 2 + night, 3 + noon, 4 + bedtime, then these.
const COUNT_SLOTS: Record<number, TimeSlot[]> = {
  1: ['morning'], 2: ['morning', 'night'], 3: ['morning', 'noon', 'night'], 4: ['morning', 'noon', 'night', 'bedtime'],
};
const EXTRA_TIMES = ['16:00', '06:00', '10:00', '14:00'];

/** `weekdays`: a stored medicine's dose days (ISO day numbers; absent means every day). A paper never has them. */
export type ScanSchedule = Partial<Record<Slot, boolean>> & { custom_times?: string[]; weekdays?: number[] | null };

/** One medicine line as /api/ocr/parse returns it in `medications`. */
export interface ScannedMedicine {
  med_name: string;
  dosage: string;
  quantity: string;
  pill_count: number | null;
  unit?: string;
  frequency_text?: string;
  instructions: string;
  times_per_day?: number | null;
  /** The upper end of a printed range (一天3-4次 → 4); null when the paper gives one count. */
  max_per_day?: number | null;
  interval_hours?: number | null;
  days?: number | null;
  amount_each_intake: string;
  units_per_dose?: number | null;
  form?: string;
  dose_form?: DoseForm;
  as_needed?: boolean;
  schedule_time: ScanSchedule;
  schedule_source?: 'icons' | 'text' | 'none';
  stock?: number | null;
  total_intake: string;
  intake_time_label: string;
  warning: string;
  pill_description: string;
  clinical_uses: string;
  manufacturer: string;
  /** The use-before date printed on this medicine's own line (ISO or 'N/A'); an older answer has none. */
  med_use_before?: string;
}

/** The whole answer: the first medicine at the top level (older clients), every medicine in `medications`. */
export interface ScanResult extends ScannedMedicine {
  hospital: string;
  prescription_no: string;
  use_before: string;
  physician: string;
  pharmacist: string;
  patient_name: string;
  date_dispensed: string;
  pharmacy?: string;
  visit_date?: string;
  document_type?: string;
  /** The prescription's fill-by date (處方期限, ISO or 'N/A'): only kept with the paper's facts, no rule uses it. */
  fill_by?: string;
  /** How many medicines the paper had, kept when a stored result is cut down to the medicines left. */
  medicine_count?: number;
  medications?: ScannedMedicine[];
}

export type DraftStatus = 'idle' | 'saving' | 'saved' | 'failed';

/** How a medicine on the paper relates to the patient's list (sortDrafts). */
export type DraftKind = 'new' | 'repeated' | 'same_bag' | 'renew' | 'renew_check';
/** Why a medicine cannot be saved: its course ended, or the medicine itself is past its date. */
export type DraftBlock = 'ended' | 'expired';

/** A medicine the patient has, with the keys GET /api/medications returns. */
export interface ActiveMedicine {
  id: number; name: string; dosage: string | null; dose_form: DoseForm | null; units_per_dose: number | null;
  schedule_time: ScanSchedule | null; use_before: string | null; pills_remaining: number;
  prescription_meta: Record<string, unknown> | null;
  /** The stored dose limits; null is the default worked out from the dose times. */
  min_interval_minutes: number | null; max_daily_doses: number | null;
}

/** What a renewal would change: the pills added to those left, and the last day before and after. */
export interface Renewal {
  medId: number; addPills: number; oldPills: number; oldLastDay: string; newLastDay: string;
  /** The new last day was worked out from the paper's days, so it is a course end (not a printed date). */
  fromDays: boolean;
  /** The paper's dose times at the clock times the patient has set (when-taken.atOwnTimes), when one is not the usual. */
  ownTimes?: Partial<Record<TimeSlot, boolean>> & { custom_times?: string[] };
}

/** One editable medicine card. Number fields are kept as the text the user typed. */
export interface MedicineDraft {
  include: boolean;
  name: string;
  dosage: string;
  doseForm: DoseForm;
  stock: string;
  unitsPerDose: string;
  /** Doses a day; for an as-needed medicine, its fixed times only (maxDaily is its limit). */
  timesPerDay: string;
  /** As needed: the most doses a day (max_daily_doses), never turned into dose times. */
  maxDaily: string;
  days: string;
  lastDay: string;
  slots: Record<Slot, boolean>;
  customTimes: string[];
  asNeeded: boolean;
  /** Set by sortDrafts from the card's current values, with the block, the matches and the renewal. */
  kind?: DraftKind;
  block?: DraftBlock | null;
  /** The ids of the active medicines with this name. */
  matchIds?: number[];
  /** With several matches: the one the patient picked to renew. */
  targetId?: number;
  renewal?: Renewal | null;
  source: ScannedMedicine;
  status: DraftStatus;
  /** The i18n key of why the last save failed (never the server's raw text). */
  errorKey?: string;
}

export const na = (value: string | null | undefined): string | undefined =>
  !value || value.trim() === '' || value.trim() === 'N/A' ? undefined : value;

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const isIso = (value: unknown): value is string => typeof value === 'string' && ISO_DATE.test(value);

export function isoDate(date: Date): string {
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${month}-${day}`;
}

export function addDays(iso: string, days: number): string {
  const [year, month, day] = iso.split('-').map(Number);
  return isoDate(new Date(year, month - 1, day + days));
}

/** Every medicine of a scan: `medications`, or the top level as one medicine (an older server). */
export function medicinesOf(result: ScanResult): ScannedMedicine[] {
  return Array.isArray(result.medications) && result.medications.length > 0 ? result.medications : [result];
}

/** The default dose times for N doses a day, as the server's parser sets them. */
export function slotsForCount(count: number): { slots: Record<TimeSlot, boolean>; customTimes: string[] } {
  const slots: Record<TimeSlot, boolean> = { morning: false, noon: false, night: false, bedtime: false };
  if (!Number.isInteger(count) || count < 1) return { slots, customTimes: [] };
  for (const slot of COUNT_SLOTS[Math.min(count, 4)]) slots[slot] = true;
  const customTimes = count > 4 ? EXTRA_TIMES.slice(0, Math.min(count, MAX_TIMES) - 4) : [];
  return { slots, customTimes };
}

export function timesPerDayOf(draft: Pick<MedicineDraft, 'slots' | 'customTimes'>): number {
  return TIME_SLOTS.filter((slot) => draft.slots[slot]).length + draft.customTimes.length;
}

/** The course's first day: the dispensing date, else the visit date, else today. */
export function courseStart(result: Pick<ScanResult, 'date_dispensed' | 'visit_date'>, today: string): string {
  for (const date of [result.date_dispensed, result.visit_date]) {
    if (date && ISO_DATE.test(date)) return date;
  }
  return today;
}

/** The medicine's use-before date: the one on its own line, else the paper's; '' when none. */
export function useBeforeOf(med: ScannedMedicine, result: ScanResult): string {
  if (isIso(med.med_use_before)) return med.med_use_before;
  return isIso(result.use_before) ? result.use_before : '';
}

/**
 * The use-before date that may block a medicine: only one that surely belongs to it, the date on its own line or
 * the paper's date on a medicine bag that had exactly one medicine, for that very medicine (never a card added by
 * hand); '' when none may block.
 */
export function blockingUseBefore(med: ScannedMedicine, result: ScanResult): string {
  if (isIso(med.med_use_before)) return med.med_use_before;
  const medicines = medicinesOf(result);
  const stored = result.medicine_count;
  const count = typeof stored === 'number' && Number.isInteger(stored) && stored >= 1 ? stored : medicines.length;
  const onlyMedicine = result.document_type === 'medicine_bag' && count === 1 && med === medicines[0];
  return isIso(result.use_before) && onlyMedicine ? result.use_before : '';
}

/** The last day of reminders: start + days − 1 when the days are known, else the printed use-before date. */
export function lastDayFor(start: string, days: number | null, useBefore?: string): string {
  if (days && days > 0) return addDays(start, days - 1);
  return useBefore && ISO_DATE.test(useBefore) ? useBefore : '';
}

const countText = (count: number) => (count > 0 ? String(count) : '');

/** The most doses a day of an as-needed medicine: the upper end of a printed range, else its count. */
const printedMaximum = (med: ScannedMedicine) => med.max_per_day ?? med.times_per_day ?? null;

export function draftFrom(med: ScannedMedicine, result: ScanResult, today: string): MedicineDraft {
  const schedule = med.schedule_time || {};
  const slots = Object.fromEntries(SLOTS.map((slot) => [slot, schedule[slot] === true])) as Record<Slot, boolean>;
  const customTimes = (schedule.custom_times || []).filter((time) => /^\d{2}:\d{2}$/.test(time));
  const days = med.days ?? null;
  const doseForm: DoseForm = med.dose_form && DOSE_FORMS.includes(med.dose_form) ? med.dose_form : 'solid_oral';
  // The server's suggested stock; null means it could not count doses (a bottle used as needed, nothing printed).
  // Only an answer without `stock` (an older server) falls back to the printed count, and only for tablets: the
  // count of a bottle is bottles, not doses.
  const stock = med.stock !== undefined ? med.stock : doseForm === 'solid_oral' ? med.pill_count : null;
  const asNeeded = med.as_needed === true;
  const lastDay = lastDayFor(courseStart(result, today), days, useBeforeOf(med, result));
  const maximum = printedMaximum(med);
  return {
    // A course that ended by the paper's dates starts unticked: saving it would only remind for the rest of today.
    include: !(lastDay !== '' && lastDay < today),
    name: na(med.med_name) ?? '',
    dosage: na(med.dosage) ?? '',
    doseForm,
    stock: stock != null ? String(stock) : '',
    unitsPerDose: String(med.units_per_dose ?? 1),
    timesPerDay: asNeeded
      ? countText(timesPerDayOf({ slots, customTimes }))
      : med.times_per_day ? String(med.times_per_day) : '',
    maxDaily: asNeeded && maximum ? String(maximum) : '',
    days: days ? String(days) : '',
    lastDay,
    slots,
    customTimes,
    asNeeded,
    source: med,
    status: 'idle',
  };
}

/** A draft after the user typed a number of doses a day: that count's usual times; the meal marks stay. */
export function withTimesPerDay(draft: MedicineDraft, text: string): MedicineDraft {
  const count = Number(text);
  if (text.trim() === '' || !Number.isInteger(count) || count < 1 || count > MAX_TIMES) {
    return { ...draft, timesPerDay: text };
  }
  const { slots, customTimes } = slotsForCount(count);
  return { ...draft, timesPerDay: text, slots: { ...draft.slots, ...slots }, customTimes };
}

/** As needed on or off. The dose times stay as they are; on, the paper's daily maximum fills an empty limit. */
export function withAsNeeded(draft: MedicineDraft, on: boolean): MedicineDraft {
  const maximum = printedMaximum(draft.source);
  return {
    ...draft,
    asNeeded: on,
    maxDaily: on && draft.maxDaily === '' && maximum ? String(maximum) : draft.maxDaily,
    timesPerDay: countText(timesPerDayOf(draft)),
  };
}

export function withSlot(draft: MedicineDraft, slot: Slot, on: boolean): MedicineDraft {
  const next = { ...draft, slots: { ...draft.slots, [slot]: on } };
  if (!(TIME_SLOTS as Slot[]).includes(slot)) return next;
  return { ...next, timesPerDay: countText(timesPerDayOf(next)) };
}

export function withoutCustomTime(draft: MedicineDraft, time: string): MedicineDraft {
  const next = { ...draft, customTimes: draft.customTimes.filter((value) => value !== time) };
  return { ...next, timesPerDay: countText(timesPerDayOf(next)) };
}

export function withDays(draft: MedicineDraft, text: string, start: string): MedicineDraft {
  const days = Number(text);
  const valid = text.trim() !== '' && Number.isInteger(days) && days >= 1 && days <= 365;
  return { ...draft, days: text, lastDay: valid ? addDays(start, days - 1) : draft.lastDay };
}

/** A medicine name compared without case, spaces or dots ("Gastro F.C. tablets" = "GASTRO FC TABLETS"). */
const nameKey = (name: string) => name.normalize('NFKC').toUpperCase().replace(/[\s.．·・]+/g, '');

export function sameName(a: string, b: string): boolean {
  return nameKey(a) !== '' && nameKey(a) === nameKey(b);
}

/** A strength compared without case or spaces; its dots are kept, so 2.5mg is not 25mg. */
const strengthKey = (text: string) => text.normalize('NFKC').toUpperCase().replace(/\s+/g, '');

/** Two strengths compared without case or spaces. Both empty is the same; one empty cannot be told. */
export function sameStrength(a: string, b: string): 'same' | 'different' | 'unknown' {
  const first = na(a);
  const second = na(b);
  if (first === undefined && second === undefined) return 'same';
  if (first === undefined || second === undefined) return 'unknown';
  return strengthKey(first) === strengthKey(second) ? 'same' : 'different';
}

const CLOCK = /^\d{2}:\d{2}$/;

/** A JSON column as the server gives it (text) or as an object: that object, or null when it is not one. */
function jsonObject(value: unknown): Record<string, unknown> | null {
  let parsed = value;
  if (typeof value === 'string') {
    try {
      parsed = JSON.parse(value);
    } catch {
      return null;
    }
  }
  return parsed !== null && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed as Record<string, unknown> : null;
}

const finiteOr = <T>(value: unknown, fallback: T): number | T =>
  typeof value === 'number' && Number.isFinite(value) ? value : fallback;
const textOrNull = (value: unknown): string | null => (typeof value === 'string' ? value : null);

/**
 * One medicine row made safe for the rules: the JSON columns parsed (they arrive as text), the custom times only
 * HH:MM texts, numbers only finite numbers, and anything else of the wrong kind null.
 */
export function activeMedicineOf(row: unknown): ActiveMedicine {
  const source = (row !== null && typeof row === 'object' ? row : {}) as Record<string, unknown>;
  const schedule = jsonObject(source.schedule_time);
  const times = schedule?.custom_times;
  return {
    id: source.id as number,
    name: source.name as string,
    dosage: textOrNull(source.dosage),
    dose_form: DOSE_FORMS.includes(source.dose_form as DoseForm) ? source.dose_form as DoseForm : null,
    units_per_dose: finiteOr(source.units_per_dose, null),
    schedule_time: schedule && {
      ...schedule,
      custom_times: Array.isArray(times) ? times.filter((time): time is string => typeof time === 'string' && CLOCK.test(time)) : [],
    },
    use_before: textOrNull(source.use_before),
    pills_remaining: finiteOr(source.pills_remaining, 0),
    prescription_meta: jsonObject(source.prescription_meta),
    min_interval_minutes: finiteOr(source.min_interval_minutes, null),
    max_daily_doses: finiteOr(source.max_daily_doses, null),
  };
}

/**
 * Whether a card takes the medicine as the patient's list does: form, amount, as needed, times (a part of the day
 * the paper names is the time the patient has set for it), dose days,
 * strength, and a limit the paper states (a number other than the stored one; a stored null is the default). A
 * limit the card does not state changes nothing. A medicine taken only on some days of the week is always
 * 'changed': a paper cannot say so.
 */
export function sameWay(draft: MedicineDraft, medicine: ActiveMedicine): 'same' | 'changed' | 'unknown' {
  const schedule = medicine.schedule_time;
  const strength = sameStrength(draft.dosage, medicine.dosage ?? '');
  const ownTimes = atOwnTimes({ ...draft.slots, custom_times: draft.customTimes }, schedule);
  const weekdays = schedule?.weekdays;
  const someDays = Array.isArray(weekdays) && ![1, 2, 3, 4, 5, 6, 7].every((day) => weekdays.includes(day));
  const limits = doseLimits(draft);
  const otherLimit = (['max_daily_doses', 'min_interval_minutes'] as const).some((key) =>
    typeof limits[key] === 'number' && limits[key] !== medicine[key]);
  const changed = draft.doseForm !== (medicine.dose_form ?? 'solid_oral')
    || Number(draft.unitsPerDose || 1) !== (medicine.units_per_dose ?? 1)
    || draft.asNeeded !== (medicine.prescription_meta?.as_needed === true)
    || MEAL_SLOTS.some((slot) => draft.slots[slot] !== (schedule?.[slot] === true))
    || clockTimes(ownTimes).join() !== clockTimes(schedule).join()
    || someDays
    || strength === 'different'
    || otherLimit;
  if (changed) return 'changed';
  return strength === 'unknown' ? 'unknown' : 'same';
}

/** A medicine's course end: its last day when that came from a number of days; '' when none. */
export function courseEndOf(medicine: ActiveMedicine): string {
  return isIso(medicine.use_before) && medicine.use_before === medicine.prescription_meta?.course_end
    ? medicine.use_before : '';
}

/** The days of a card as a whole number from 1 to 365, or null. */
function wholeDays(text: string): number | null {
  const days = Number(text);
  return text.trim() !== '' && Number.isInteger(days) && days >= 1 && days <= 365 ? days : null;
}

/**
 * Whether a renewal's last day comes from the paper's days: the medicine has a course end, or its last day has
 * already passed (a stale date: the new bag's days start a course).
 */
function lastDayFromDays(medicine: ActiveMedicine, today: string): boolean {
  const old = isIso(medicine.use_before) ? medicine.use_before : '';
  return courseEndOf(medicine) !== '' || (old !== '' && old < today);
}

/**
 * What renewing `medicine` from this card would change. The new pills follow the old ones: with a course end they
 * start the day after it, or on the dispensing date when the old course is over. A medicine whose last day has
 * passed starts a course on the dispensing date, or without days takes the new paper's printed date. Otherwise only
 * pills are added, and the last day is the paper's use-before date ('' when none). A course end without days gives
 * no last day ('').
 */
export function renewalFor(draft: MedicineDraft, medicine: ActiveMedicine, result: ScanResult, today: string): Renewal {
  const stock = Number(draft.stock);
  const end = courseEndOf(medicine);
  const days = wholeDays(draft.days);
  let newLastDay = useBeforeOf(draft.source, result);
  let fromDays = false;
  if (lastDayFromDays(medicine, today)) {
    if (days !== null) {
      const start = courseStart(result, today);
      const first = end !== '' && addDays(end, 1) > start ? addDays(end, 1) : start;
      newLastDay = addDays(first, days - 1);
      fromDays = true;
    } else if (end !== '') {
      newLastDay = '';
    }
  }
  const { morning, noon, night, bedtime } = draft.slots;
  const times = { morning, noon, night, bedtime, custom_times: draft.customTimes };
  const ownTimes = atOwnTimes(times, medicine.schedule_time);
  return {
    medId: medicine.id,
    addPills: Number.isFinite(stock) && stock > 0 ? stock : 0,
    oldPills: medicine.pills_remaining,
    oldLastDay: medicine.use_before ?? '',
    newLastDay,
    fromDays,
    ...(ownTimes !== times && { ownTimes }),
  };
}

/**
 * Every card's kind, block, matches and renewal, worked out again from its current values (sorting twice changes
 * nothing). A card that turns into a renewal, or whose renewal now names another medicine, is unticked: the
 * patient chooses every renewal. Repeated, same-bag and blocked cards can never be ticked. Saved cards are left as
 * they are, but still count as earlier lines of the paper.
 */
export function sortDrafts(
  drafts: MedicineDraft[], medicines: ActiveMedicine[], result: ScanResult, today: string,
): MedicineDraft[] {
  const known = medicines.map(activeMedicineOf);
  return drafts.map((draft, index) => {
    if (draft.status === 'saved') return draft;
    // Printed twice: a read strength when an earlier line has the same read strength; an unread one when an
    // earlier line of the name exists or a later one has a read strength (the read lines are the ones kept).
    const named = (other: MedicineDraft) => sameName(other.name, draft.name);
    const read = (other: MedicineDraft) => na(other.dosage) !== undefined;
    const earlierLines = drafts.slice(0, index).filter(named);
    const repeated = read(draft)
      ? earlierLines.some((earlier) => read(earlier) && sameStrength(earlier.dosage, draft.dosage) === 'same')
      : earlierLines.length > 0 || drafts.slice(index + 1).some((later) => named(later) && read(later));
    const matches = known.filter((medicine) => sameName(medicine.name, draft.name));
    const matchIds = matches.map((medicine) => medicine.id);
    let kind: DraftKind;
    let renewal: Renewal | null = null;
    if (repeated) {
      kind = 'repeated';
    } else if (matches.length === 0) {
      kind = 'new';
    } else if (matches.length > 1) {
      kind = 'renew_check';
      const target = matches.find((medicine) => medicine.id === draft.targetId);
      renewal = target ? renewalFor(draft, target, result, today) : null;
    } else {
      const medicine = matches[0];
      const paperDate = result.date_dispensed;
      const medicineDate = medicine.prescription_meta?.date_dispensed;
      const bothDates = isIso(paperDate) && isIso(medicineDate);
      if (bothDates && paperDate <= medicineDate) {
        kind = 'same_bag';
      } else {
        renewal = renewalFor(draft, medicine, result, today);
        const plain = bothDates && paperDate > medicineDate
          && sameWay(draft, medicine) === 'same'
          && renewal.addPills > 0
          && cardProblem({ ...draft, kind: 'renew' }, today) === null
          && !(lastDayFromDays(medicine, today) && renewal.newLastDay === '');
        kind = plain ? 'renew' : 'renew_check';
      }
    }
    let block: DraftBlock | null = null;
    if (kind !== 'repeated' && kind !== 'same_bag') {
      const useBefore = blockingUseBefore(draft.source, result);
      // A renewal without a new last day keeps the medicine's old one.
      const kept = renewal && isIso(renewal.oldLastDay) ? renewal.oldLastDay : '';
      const lastDay = kind === 'new' ? draft.lastDay : renewal?.newLastDay || kept;
      if (useBefore !== '' && useBefore < today) block = 'expired';
      else if (lastDay !== '' && lastDay < today) block = 'ended';
    }
    const unconsented = (kind === 'renew' || kind === 'renew_check')
      && (draft.kind !== kind || draft.renewal?.medId !== renewal?.medId);
    const include = kind === 'repeated' || kind === 'same_bag' || block !== null || unconsented
      ? false : draft.include;
    return { ...draft, kind, block, matchIds, renewal, include };
  });
}

export type DraftProblem =
  | 'name' | 'stock' | 'unitsPerDose' | 'stockLow' | 'maxDaily' | 'days' | 'tooManyTimes' | 'lastDay' | 'lastDayPast';

/** What keeps a draft from being saved, or null. `today` (YYYY-MM-DD) also refuses a last day that has passed. */
export function draftProblem(draft: MedicineDraft, today?: string): DraftProblem | null {
  if (!draft.name.trim()) return 'name';
  const stock = draft.stock.trim() === '' ? 0 : Number(draft.stock);
  if (!Number.isFinite(stock) || stock < 0 || stock >= 1_000_000) return 'stock';
  const units = draft.unitsPerDose.trim() === '' ? 1 : Number(draft.unitsPerDose);
  if (!Number.isFinite(units) || units <= 0 || units >= 100) return 'unitsPerDose';
  // With less than one dose on hand no dose can be recorded: the camera, Reachy and "Take now" all refuse.
  if (stock < units) return 'stockLow';
  if (draft.asNeeded && draft.maxDaily.trim() !== '') {
    const most = Number(draft.maxDaily);
    if (!Number.isInteger(most) || most < 1 || most > 24) return 'maxDaily';
  }
  if (draft.days.trim() !== '') {
    const days = Number(draft.days);
    if (!Number.isInteger(days) || days < 1 || days > 365) return 'days';
  }
  if (timesPerDayOf(draft) > MAX_TIMES) return 'tooManyTimes';
  if (draft.lastDay !== '' && !ISO_DATE.test(draft.lastDay)) return 'lastDay';
  if (today && draft.lastDay !== '' && draft.lastDay < today) return 'lastDayPast';
  return null;
}

/** What keeps a sorted card from being saved: a renewal card's own last day is not used, so it is not judged. */
export function cardProblem(draft: MedicineDraft, today: string): DraftProblem | null {
  const renewal = draft.kind === 'renew' || draft.kind === 'renew_check';
  return draftProblem(renewal ? { ...draft, lastDay: '' } : draft, today);
}

/** The i18n key for a failed save: the page's own words, never the server's raw text. */
export function saveErrorKey(status: number | null, detail: unknown): string {
  if (status === 401) return 'scan.notLoggedIn';
  if (status === 403 && detail === 'consent_required') return 'scan.errors.consent_required';
  return 'scan.saveOneFailed';
}

/** Only one tablet or capsule a dose may be recorded by the camera alone (robot and browser). */
export function autoRecordable(draft: Pick<MedicineDraft, 'doseForm' | 'unitsPerDose'>): boolean {
  const units = draft.unitsPerDose.trim() === '' ? 1 : Number(draft.unitsPerDose);
  return draft.doseForm === 'solid_oral' && units === 1;
}

const round2 = (value: number) => Math.round(value * 100) / 100;
/** How early a dose may be recorded (the server's DOSE_EARLY_MINUTES), kept as slack in a days-long interval. */
const DOSE_EARLY_MINUTES = 120;

/** Overdose-protection limits from the paper (null = the server's default from the dose times). */
export function doseLimits(draft: MedicineDraft): { max_daily_doses?: number | null; min_interval_minutes?: number | null } {
  const med = draft.source;
  const interval = med.interval_hours ?? null;
  if (draft.asNeeded) {
    // Taken only when needed: at most N a day, at least the printed interval apart.
    const most = Number(draft.maxDaily);
    return {
      max_daily_doses: draft.maxDaily.trim() !== '' && Number.isInteger(most) ? Math.min(24, Math.max(1, most)) : null,
      min_interval_minutes: interval ? Math.min(2880, Math.max(30, interval * 60)) : null,
    };
  }
  const limits: { max_daily_doses?: number; min_interval_minutes?: number } = {};
  // 一天3-4次: reminders for 3, a fourth dose allowed.
  if (med.max_per_day && med.max_per_day > timesPerDayOf(draft)) limits.max_daily_doses = Math.min(24, med.max_per_day);
  // Every other day (QOD): the schedule reminds daily, so the gap keeps a dose from being taken a day early.
  if (interval && interval > 24) {
    limits.min_interval_minutes = Math.min(2880, Math.max(30, interval * 60 - DOSE_EARLY_MINUTES));
  }
  return limits;
}

/** The POST /api/medications body for one kept draft. */
export function medicationPayload(draft: MedicineDraft, result: ScanResult) {
  const med = draft.source;
  const stock = draft.stock.trim() === '' ? 0 : round2(Number(draft.stock));
  const units = draft.unitsPerDose.trim() === '' ? 1 : round2(Number(draft.unitsPerDose));
  const hasSchedule = timesPerDayOf(draft) > 0 || MEAL_SLOTS.some((slot) => draft.slots[slot]);
  const days = draft.days.trim() === '' ? null : Number(draft.days);
  const timesPerDay = timesPerDayOf(draft) || (med.times_per_day ?? null);
  const printedUseBefore = useBeforeOf(med, result) || undefined;
  return {
    name: draft.name.trim(),
    dosage: draft.dosage.trim() || null,
    total_pills: Math.round(stock),
    pills_remaining: stock,
    instructions: na(med.instructions) ?? null,
    warning: na(med.warning) ?? null,
    pill_description: na(med.pill_description) ?? null,
    use_before: draft.lastDay || null,
    is_active: true,
    dose_form: draft.doseForm,
    units_per_dose: units,
    schedule_time: hasSchedule
      ? {
          morning: draft.slots.morning, noon: draft.slots.noon, night: draft.slots.night,
          bedtime: draft.slots.bedtime, before_meals: draft.slots.before_meals,
          after_meals: draft.slots.after_meals, custom_times: draft.customTimes,
        }
      : null,
    ...doseLimits(draft),
    prescription_meta: {
      // use_before above ends the reminders. course_end says it is the course's last day, not an expiry date (the
      // Medications and Schedule pages word it so); the paper's own use-before date is kept apart.
      // A last day worked out from the days is a course end even when it falls on the printed date.
      course_end: draft.lastDay && (draft.lastDay !== printedUseBefore || wholeDays(draft.days) !== null)
        ? draft.lastDay : undefined,
      printed_use_before: printedUseBefore,
      fill_by: na(result.fill_by),
      as_needed: draft.asNeeded || undefined,
      clinical_uses: na(med.clinical_uses),
      manufacturer: na(med.manufacturer),
      hospital: na(result.hospital),
      pharmacy: na(result.pharmacy),
      prescription_no: na(result.prescription_no),
      physician: na(result.physician),
      pharmacist: na(result.pharmacist),
      patient_name: na(result.patient_name),
      date_dispensed: na(result.date_dispensed),
      visit_date: na(result.visit_date),
      quantity: na(med.quantity),
      amount_each_intake: na(med.amount_each_intake),
      frequency_text: na(med.frequency_text),
      times_per_day: timesPerDay,
      days,
      form: med.form,
      total_intake_calc: na(med.total_intake),
      intake_time_label: na(med.intake_time_label),
    },
  };
}

/**
 * The card as the medicine would stand after its renewal: its new last day in place of the paper's, marked a course
 * end only when it was worked out from the days (a printed date is never one, though the card has days), and its dose
 * times at the patient's own clock times.
 */
export function renewalPayload(draft: MedicineDraft, result: ScanResult): ReturnType<typeof medicationPayload> {
  const renewal = draft.renewal;
  const body = medicationPayload({ ...draft, lastDay: renewal?.newLastDay ?? '' }, result);
  const courseEnd = renewal?.fromDays ? renewal.newLastDay : undefined;
  return {
    ...body,
    schedule_time: body.schedule_time && { ...body.schedule_time, ...renewal?.ownTimes },
    prescription_meta: { ...body.prescription_meta, course_end: courseEnd },
  };
}
