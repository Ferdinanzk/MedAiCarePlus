// when-taken.ts: when a medicine is taken. The web's only owner of the clock times of the parts of the day, of which time
// belongs to which part, and of the rule that a medicine without a time is saved only when somebody said it is taken only
// when needed. The Medications form and list and the Scan page ask here; the words are in when-words.ts.
import { partOfHour, type DayPart } from './day-plan.ts';
import type { DoseForm, TimeSlot } from './scan.ts';

/** The clock times of the parts of the day, as the server sets them (schedule.PRESET_TIMES; tests/web-owners.unit.ts
 *  compares). Before or after meals never moves them. */
export const PRESET_TIMES: Record<TimeSlot, string> = { morning: '08:00', noon: '12:00', night: '20:00', bedtime: '22:00' };
export const DAY_SLOTS = Object.keys(PRESET_TIMES) as TimeSlot[];
export const WEEKDAYS = [1, 2, 3, 4, 5, 6, 7];

/** A medicine's dose times as stored (and its meal mark, which is never a time by itself). */
export interface ScheduleTime {
  morning: boolean;
  noon: boolean;
  night: boolean;
  bedtime: boolean;
  before_meals: boolean;
  after_meals: boolean;
  custom_times: string[];
  weekdays: number[] | null;   // ISO 1 (Mon) .. 7 (Sun); null = every day
}

export const EMPTY_SCHEDULE: ScheduleTime = {
  morning: false, noon: false, night: false,
  bedtime: false, before_meals: false, after_meals: false,
  custom_times: [], weekdays: null,
};

/** Normalize JSON fields returned by asyncpg into the UI's object shape. */
export function normalizeScheduleTime(value: unknown): ScheduleTime | null {
  let candidate = value;
  if (typeof candidate === 'string') {
    try {
      candidate = JSON.parse(candidate);
    } catch {
      return null;
    }
  }
  if (!candidate || typeof candidate !== 'object' || Array.isArray(candidate)) return null;

  // Older builds spread a serialized schedule string into an object while
  // editing. Recover that payload when it is still present in the database
  // (for example, keys "0", "1", ... containing the JSON characters).
  const raw = candidate as Record<string, unknown>;
  const numericKeys = Object.keys(raw)
    .filter((key) => /^\d+$/.test(key))
    .sort((a, b) => Number(a) - Number(b));
  if (numericKeys.length >= 2 && numericKeys.every((key) => typeof raw[key] === 'string' && String(raw[key]).length <= 1)) {
    try {
      candidate = JSON.parse(numericKeys.map((key) => String(raw[key])).join(''));
    } catch {
      // Fall through to the known boolean fields below.
    }
  }
  if (!candidate || typeof candidate !== 'object' || Array.isArray(candidate)) return null;
  const source = candidate as Record<string, unknown>;
  const customTimes = Array.isArray(source.custom_times)
    ? source.custom_times.filter((time): time is string => typeof time === 'string' && /^\d{2}:\d{2}$/.test(time))
    : [];
  const weekdays = Array.isArray(source.weekdays)
    ? source.weekdays.filter((day): day is number => Number.isInteger(day) && day >= 1 && day <= 7)
    : [];
  return {
    morning: Boolean(source.morning),
    noon: Boolean(source.noon),
    night: Boolean(source.night),
    bedtime: Boolean(source.bedtime),
    before_meals: Boolean(source.before_meals),
    after_meals: Boolean(source.after_meals),
    custom_times: [...new Set(customTimes)].sort(),
    weekdays: weekdays.length > 0 && weekdays.length < 7 ? [...new Set(weekdays)].sort() : null,
  };
}

/** The schedule the form posts: null when it holds nothing at all, and no `weekdays` for every day. */
export function scheduleToSend(form: ScheduleTime) {
  const schedule = normalizeScheduleTime(form);
  if (!schedule || (clockTimes(schedule).length === 0 && !schedule.before_meals && !schedule.after_meals)) return null;
  const { weekdays, ...rest } = schedule;
  return weekdays ? { ...rest, weekdays } : rest;
}

type Times = Partial<Record<TimeSlot, boolean>> & { custom_times?: string[] };

/** Every clock time the schedule creates a dose at, in order. */
export function clockTimes(schedule: Times | null | undefined): string[] {
  if (!schedule) return [];
  return [...new Set([...DAY_SLOTS.filter((slot) => schedule[slot] === true).map((slot) => PRESET_TIMES[slot]),
    ...schedule.custom_times ?? []])].sort();
}

/** The part of the day a clock time falls in, as the Today page heads it (day-plan.partOfHour). */
export const partOfTime = (time: string): DayPart => partOfHour(Number(time.slice(0, 2)));

const SLOT_OF_PART: Partial<Record<DayPart, TimeSlot>> = { morning: 'morning', noon: 'noon', evening: 'night', bedtime: 'bedtime' };
const slotOf = (time: string) => SLOT_OF_PART[partOfTime(time)];
const minutes = (time: string) => Number(time.slice(0, 2)) * 60 + Number(time.slice(3, 5));

/**
 * The time on each part-of-day button (null: not chosen), and the times that stand beside them. The server knows the four
 * fixed times only, so a changed one is stored among the custom times (breakfast at 7: custom_times ["07:00"], no
 * `morning`). Which button it belongs to is read from the clock, never stored: the same data always looks the same. Of
 * several times in one part of the day the button has the one nearest its usual time.
 */
export function buttonTimes(schedule: Times): { slots: Record<TimeSlot, string | null>; others: string[] } {
  const times = clockTimes(schedule);
  const slots = Object.fromEntries(DAY_SLOTS.map((slot) => {
    const away = (time: string) => Math.abs(minutes(time) - minutes(PRESET_TIMES[slot]));
    const [nearest] = times.filter((time) => slotOf(time) === slot).sort((a, b) => away(a) - away(b));
    return [slot, nearest ?? null];
  })) as Record<TimeSlot, string | null>;
  return { slots, others: times.filter((time) => !DAY_SLOTS.some((slot) => slots[slot] === time)) };
}

export function withoutTime<T extends Times>(schedule: T, time: string) {
  const slot = DAY_SLOTS.find((name) => PRESET_TIMES[name] === time);
  return { ...schedule, ...(slot && { [slot]: false }), custom_times: (schedule.custom_times ?? []).filter((value) => value !== time) };
}

/** A usual time is the part of the day itself; any other is a custom time. */
export function withTime<T extends Times>(schedule: T, time: string) {
  const slot = DAY_SLOTS.find((name) => PRESET_TIMES[name] === time);
  const without = withoutTime(schedule, time);
  return slot ? { ...without, [slot]: true } : { ...without, custom_times: [...without.custom_times, time].sort() };
}

/**
 * The dose times of a bag at the patient's own clock times. A bag names a part of the day (早上), and 08:00 is only what
 * the app makes of that: where the patient has breakfast at 7, the bag means 07:00. A time that the bag has already
 * stays apart, so that no dose is lost.
 */
export const atOwnTimes = <T extends Times>(bag: T, stored: Times | null | undefined): T => DAY_SLOTS.reduce((times, slot) => {
  const own = stored ? buttonTimes(stored).slots[slot] : null;
  return bag[slot] === true && own !== null && !clockTimes(bag).includes(own) ? withTime(withoutTime(times, PRESET_TIMES[slot]), own) : times;
}, bag);

/** The times offered for a part of the day: every half hour in it, so a chosen one always stays on its button. */
export const timeChoices = (slot: TimeSlot): string[] => Array.from({ length: 48 }, (_, index) =>
  `${String(Math.floor(index / 2)).padStart(2, '0')}:${index % 2 ? '30' : '00'}`).filter((time) => slotOf(time) === slot);

/** Whether meals have anything to do with it: not for drops, creams, inhalers or injections. */
export const byMouth = (form: DoseForm) => form === 'solid_oral' || form === 'liquid';

/**
 * Nobody is reminded of a medicine without a time, also when it has a meal mark. It is saved like that only after
 * somebody answered that it is taken only when needed; until then a page asks (the forms) or says so (the list). The
 * practice medicine (api_reachy's demo dose) has no time on purpose.
 */
export const lacksTime = ({ times, asNeeded, practice = false }: { times: number; asNeeded: boolean; practice?: boolean }) =>
  times === 0 && !asNeeded && !practice;

type Meta = Record<string, unknown> | null | undefined;
export const isAsNeeded = (meta: Meta) => meta?.as_needed === true;
export const isPractice = (meta: Meta) => Boolean(meta?.demo);

/** The stored facts of the paper with the as-needed mark as the form has it: the mark the Scan page saves. */
export function metaToSend(stored: Meta, asNeeded: boolean): Record<string, unknown> | null {
  if (isAsNeeded(stored) === asNeeded) return stored ?? null;
  if (asNeeded) return { ...stored, as_needed: true };
  const rest = Object.fromEntries(Object.entries(stored ?? {}).filter(([key]) => key !== 'as_needed'));
  return Object.keys(rest).length > 0 ? rest : null;
}
