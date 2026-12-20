// when-words.ts: when a medicine is taken, in words: the same on the Medications form, its list and the Scan page. What
// the words are about is when-taken.ts's; the parts of the day are named as the Today page heads them.
import type { TFunction } from 'i18next';
import type { DoseForm, MealSlot } from './scan';
import { byMouth, clockTimes, partOfTime, WEEKDAYS, type ScheduleTime } from './when-taken';

type Marks = Partial<Record<MealSlot, boolean>> | null | undefined;
type Schedule = (Partial<ScheduleTime> & Marks) | null | undefined;
const MARKS: MealSlot[] = ['before_meals', 'after_meals'];

/** Drops and creams are used, not eaten: the words with a verb take this (i18next context, the keys that end in _use). */
export const verb = (form: DoseForm) => ({ context: byMouth(form) ? undefined : 'use' });

/** A clock time with its part of the day: 早上 08:00. */
export const timeWords = (t: TFunction, time: string) => t('when.time', { part: t(`today.parts.${partOfTime(time)}`), time });

/** All dose times: 早上 08:00、下午 16:00、晚上 20:00; '' when there are none. */
export const timesWords = (t: TFunction, schedule: Schedule) =>
  clockTimes(schedule).map((time) => timeWords(t, time)).join(t('today.comma'));

/** Before or after meals, as it is marked; '' without a mark. */
export const mealWords = (t: TFunction, marks: Marks) =>
  MARKS.filter((mark) => marks?.[mark] === true).map((mark) => t(`when.meals.${mark}`)).join(t('today.comma'));

/** The end of a sentence about the times: ，飯後吃. Nothing for older medicines that carry both marks. */
function mealEnd(t: TFunction, marks: Marks, form: DoseForm): string {
  const set = MARKS.filter((mark) => marks?.[mark] === true);
  return set.length === 1 ? t(`when.taken.${set[0]}`, verb(form)) : '';
}

/** Beside one dose: 飯後吃; '' unless the medicine is marked for exactly one of the two. */
export function mealLine(t: TFunction, marks: Marks, form: DoseForm): string {
  const set = MARKS.filter((mark) => marks?.[mark] === true);
  return set.length === 1 ? t(`when.mealLine.${set[0]}`, verb(form)) : '';
}

function plain(t: TFunction, schedule: Schedule, form: DoseForm) {
  const days = schedule?.weekdays;
  return {
    days: days ? t('when.someDays', { days: WEEKDAYS.filter((day) => days.includes(day)).map((day) => t(`medications.weekday.${day}`)).join(t('today.comma')) })
      : t('when.everyDay'),
    times: clockTimes(schedule).join(t('today.comma')),
    meal: mealEnd(t, schedule, form),
  };
}

/** One line of the list: 每天 08:00、20:00，飯後吃. */
export const scheduleWords = (t: TFunction, schedule: Schedule, form: DoseForm) => t('when.schedule', plain(t, schedule, form));

/**
 * The sentence beside the save button: what will happen with the medicine as the form has it now. It promises a reminder
 * only when one comes: not for a stopped medicine, nor after its last day (`last`).
 */
export function planWords(t: TFunction, { schedule, asNeeded, practice, active, doseForm, last }: {
  schedule: ScheduleTime; asNeeded: boolean; practice: boolean; active: boolean; doseForm: DoseForm;
  last: { iso: string; over: boolean } | null;
}): { tone: 'fine' | 'info' | 'look'; text: string } {
  const words = plain(t, schedule, doseForm);
  if (!active) return { tone: 'info', text: t('when.plan.stopped') };
  if (words.times === '') {
    if (asNeeded) return { tone: 'info', text: t('when.plan.needed', { ...words, ...verb(doseForm) }) };
    return practice ? { tone: 'info', text: t('when.plan.practice') } : { tone: 'look', text: t('when.plan.missing') };
  }
  if (last?.over) return { tone: 'look', text: t('when.plan.over', { date: last.iso }) };
  const until = last ? t('when.plan.until', { date: last.iso }) : '';
  return { tone: 'fine', text: t(asNeeded ? 'when.plan.remindToo' : 'when.plan.remind', { ...words, until, ...verb(doseForm) }) };
}
