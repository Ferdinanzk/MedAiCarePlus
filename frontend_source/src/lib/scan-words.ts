// scan-words.ts: a card of the Scan page in words, for the medicine's own page and for the list before saving.
import type { TFunction } from 'i18next';
import { na, sameStrength } from './scan';
import type { ActiveMedicine, DoseForm, MedicineDraft, ScanSchedule } from './scan';
import type { SentBody } from './scan-cards';
import { clockTimes } from './when-taken';
import { mealWords, timesWords, verb } from './when-words';

const FAR_DAYS = 300;

/** A day as people say it: 12月23日（星期三）, with the year only when it is far enough away to be mistaken. */
export function dayText(t: TFunction, iso: string, language: string): string {
  const date = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(date.getTime())) return iso;
  const far = Math.abs(date.getTime() - Date.now()) > FAR_DAYS * 86_400_000;
  return t('scan.day', {
    date: date.toLocaleDateString(language, { year: far ? 'numeric' : undefined, month: 'long', day: 'numeric' }),
    weekday: date.toLocaleDateString(language, { weekday: 'long' }),
  });
}

/** Parts of one sentence: 早上、中午、晚上 (`list`), or 28 錠，每日1次，28 天. */
export const join = (t: TFunction, parts: (string | false | null | undefined)[], list = false) =>
  parts.filter(Boolean).join(t(list ? 'scan.listComma' : 'scan.comma'));

/** When a LINE photo came: 14:05. */
export function clockTime(iso: string): string {
  const d = new Date(iso);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

/** What the photo says about the medicine, as it was read: 15 錠，一天3次，每次1錠，5 天. Never shown as a value. */
export function printedText(t: TFunction, draft: MedicineDraft): string {
  const med = draft.source;
  return join(t, [na(med.quantity), na(med.frequency_text ?? med.instructions), na(med.amount_each_intake),
    med.days ? t('scan.daysCount', { count: med.days }) : undefined]);
}

// The values, in words: all from the body the post sends (scan-cards.sentBody), so what is confirmed is what is stored.

/** Tablets in words: half a tablet is never "0.5". */
export const tabletText = (t: TFunction, amount: number) =>
  (amount === 0.5 ? t('scan.halfTablet') : t('scan.tablets', { count: amount }));

const amountOf = (t: TFunction, form: string, units: number) =>
  (form === 'solid_oral' ? tabletText(t, units) : t('scan.units', { count: units }));

/** The amount each time. */
export const amountText = (t: TFunction, sent: SentBody) => amountOf(t, sent.dose_form, sent.units_per_dose);

/** The amount on hand: tablets, or how many times the medicine can be used. */
export const stockText = (t: TFunction, sent: SentBody) =>
  t(sent.dose_form === 'solid_oral' ? 'scan.tablets' : 'scan.uses', { count: sent.pills_remaining });

/** The dose times: 早上 08:00、下午 16:00、晚上 20:00; '' when none is sent. */
export const timesText = (t: TFunction, sent: SentBody) => timesWords(t, sent.schedule_time);

/** With or without food; '' when no mark is sent. */
export const mealsText = (t: TFunction, sent: SentBody) => mealWords(t, sent.schedule_time);

/** When a medicine is taken, in words: "only when needed" when it is, then its dose times and its meal mark. */
const whenText = (t: TFunction, asNeeded: boolean, schedule: ScanSchedule, form: DoseForm) =>
  join(t, [asNeeded && t('when.needed', verb(form)), timesWords(t, schedule), mealWords(t, schedule)], true) || '—';

/** 360 minutes -> 6, 90 -> 1.5. */
export const hoursOf = (minutes: number) => Math.round((minutes / 60) * 100) / 100;

/** A medicine taken only on some days of the week (the rules' test in sameWay). */
const someWeekdays = (medicine: ActiveMedicine) => {
  const days = medicine.schedule_time?.weekdays;
  return Array.isArray(days) && ![1, 2, 3, 4, 5, 6, 7].every((day) => days.includes(day));
};

/**
 * For a "check first" card: each value the confirmed renewal (apply_way) really replaces, old and new, where they
 * differ. As the server does: an empty strength on the card keeps the medicine's, and a card with no dose time
 * keeps its dose times and meal marks; the dose form, the amount each time and the as-needed mark are always the
 * card's. The days of the week are always kept.
 */
export function renewalChanges(t: TFunction, draft: MedicineDraft, sent: SentBody, medicines: ActiveMedicine[]): string[] {
  const medicine = draft.kind === 'renew_check' ? medicines.find((med) => med.id === draft.renewal?.medId) : undefined;
  if (!medicine) return [];
  const change = (label: string, old: string, next: string) => t('scan.renewChange', { label, old, new: next });
  const lines: string[] = [];
  if (sent.dosage && sameStrength(sent.dosage, medicine.dosage ?? '') !== 'same') {
    lines.push(change(t('scan.strength'), na(medicine.dosage ?? '') ?? '—', sent.dosage));
  }
  const oldForm = medicine.dose_form ?? 'solid_oral';
  if (sent.dose_form !== oldForm) {
    lines.push(change(t('medications.doseForm'), t(`medications.doseForms.${oldForm}`), t(`medications.doseForms.${sent.dose_form}`)));
  }
  const oldUnits = medicine.units_per_dose ?? 1;
  if (sent.units_per_dose !== oldUnits) {
    lines.push(change(t('scan.facts.amount'), amountOf(t, oldForm, oldUnits), amountText(t, sent)));
  }
  const schedule = medicine.schedule_time ?? {};
  const oldAsNeeded = medicine.prescription_meta?.as_needed === true;
  const asNeeded = sent.prescription_meta.as_needed === true;
  const takesTimes = timesText(t, sent) !== '';
  const oldWhen = whenText(t, oldAsNeeded, schedule, oldForm);
  const next = takesTimes && sent.schedule_time ? sent.schedule_time : schedule;
  const newWhen = whenText(t, asNeeded, next, sent.dose_form);
  if (oldWhen !== newWhen) lines.push(change(t('scan.facts.times'), oldWhen, newWhen));
  // The two overdose limits, as the server writes them: a number the card states always; with none, the default
  // from the dose times (null) when the dose times or the as-needed mark change; else the stored limit is kept.
  const wayChanged = clockTimes(next).join() !== clockTimes(schedule).join() || asNeeded !== oldAsNeeded;
  // Written as the Medications edit form writes them: the gap in hours, at most two decimals.
  const limitText = (key: 'min_interval_minutes' | 'max_daily_doses', value: number | null) => (value === null
    ? t('scan.limitDefault') : String(key === 'min_interval_minutes' ? hoursOf(value) : value));
  for (const [key, label] of [['min_interval_minutes', 'medications.minGapHours'], ['max_daily_doses', 'medications.maxDaily']] as const) {
    const stated = sent[key];
    const stored = medicine[key];
    const limit = typeof stated === 'number' ? stated : wayChanged ? null : stored;
    if (limit !== stored) lines.push(change(t(label), limitText(key, stored), limitText(key, limit)));
  }
  if (someWeekdays(medicine)) lines.push(t('scan.renewDaysKept'));
  return lines;
}
