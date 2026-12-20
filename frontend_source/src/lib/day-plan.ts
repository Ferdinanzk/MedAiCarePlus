import { blockOf, isDue, isOpen, type DoseBlock, type DoseTiming } from './doses.ts';
import { nextStep } from './next-step.ts';

/**
 * What a dose is now, for the words and the drawing of components/DoseState. Only `due` asks for the medicine to be
 * taken; `unrecorded` is the Record's (a past dose nobody answered).
 */
export type DoseState =
  'due' | 'later' | 'awaiting' | 'blocked' | 'empty' | 'taken' | 'skipped' | 'missed' | 'unrecorded';

export interface PlanDose extends DoseTiming {
  id: number;
  pills_remaining: number;
  /** One when nobody said. */
  units_per_dose?: number;
}

export interface PlannedDose<T> {
  dose: T;
  state: DoseState;
  block: DoseBlock | null;
  /** The camera intake may be started now. */
  canStart: boolean;
  canSkip: boolean;
  /** The one the first page shows too (next-step.ts): its button is the filled one. */
  main: boolean;
}

export interface TimeSlot<T> {
  /** The first dose's time, null for doses without one. */
  at: string | null;
  doses: PlannedDose<T>[];
  kind: 'now' | 'open' | 'later' | 'closed';
}

export const DAY_PARTS = ['dawn', 'morning', 'noon', 'afternoon', 'evening', 'bedtime'] as const;
export type DayPart = typeof DAY_PARTS[number];

/** The headings of the day, as a person says them. The patterns' times of day are the server's (insights.PERIODS). */
export const dayPart = (at: string): DayPart => partOfHour(new Date(at).getHours());

export function partOfHour(hour: number): DayPart {
  return hour < 5 ? 'dawn' : hour < 11 ? 'morning' : hour < 14 ? 'noon' : hour < 17 ? 'afternoon'
    : hour < 21 ? 'evening' : 'bedtime';
}

/** Doses of the same minute together, in the order of the day; the ones without a time last. */
export function byTime<T extends { scheduled_time?: string | null }>(doses: T[]): { at: string | null; doses: T[] }[] {
  const slots = new Map<number, { at: string | null; doses: T[] }>();
  for (const dose of doses) {
    const at = dose.scheduled_time ?? null;
    const minute = at ? Math.floor(Date.parse(at) / 60_000) : Infinity;
    const slot = slots.get(minute) ?? { at, doses: [] };
    slot.doses.push(dose);
    slots.set(minute, slot);
  }
  return [...slots.entries()].sort(([a], [b]) => (a === b ? 0 : a - b)).map(([, slot]) => slot);
}

function stateOf(dose: PlanDose, block: DoseBlock | null, now: number): DoseState {
  if (dose.status === 'taken' || dose.status === 'skipped') return dose.status;
  if (dose.status === 'pending_confirmation') return 'awaiting';
  // Missed only once it is past halfway to the next one: until then the server still lets it be taken.
  if (block?.reason === 'expired') return 'missed';
  if (dose.pills_remaining < (dose.units_per_dose ?? 1)) return 'empty';
  if (block?.reason === 'too_soon' || block?.reason === 'daily_max') return 'blocked';
  return isDue(dose, now) ? 'due' : 'later';
}

const CLOSED: DoseState[] = ['taken', 'skipped', 'missed'];
// In one time slot: what needs the patient first, what is over last.
const ORDER: DoseState[] = ['due', 'awaiting', 'blocked', 'empty', 'later', 'missed', 'skipped', 'taken', 'unrecorded'];
const ahead = (dose: DoseTiming, now: number) => !!dose.scheduled_time && Date.parse(dose.scheduled_time) > now;

/** The whole day by time: every dose's state, and which slot holds the thing to do now. */
export function dayPlan<T extends PlanDose>(doses: T[], now = Date.now(), protection = true): TimeSlot<T>[] {
  const step = nextStep(doses, now, protection);
  const current = step.kind === 'due' || step.kind === 'awaiting' ? step.dose : null;
  return byTime(doses).map(({ at, doses: together }) => {
    const planned = together.map((dose): PlannedDose<T> => {
      const block = blockOf(dose, doses, now, protection);
      const state = stateOf(dose, block, now);
      return {
        dose, state, block, main: dose === current,
        canStart: (state === 'due' || state === 'later') && !block,
        canSkip: isOpen(dose) && block?.reason !== 'expired' && (dose.status === 'missed' || !ahead(dose, now)),
      };
    });
    // One that cannot be taken (no pills, just taken) leaves the filled button to another medicine of its time.
    const other = planned.some(({ main, state }) => main && (state === 'empty' || state === 'blocked'))
      && planned.find(({ state, canStart }) => state === 'due' && canStart);
    if (other) for (const one of planned) one.main = one === other;
    planned.sort((a, b) => Number(b.main) - Number(a.main) || ORDER.indexOf(a.state) - ORDER.indexOf(b.state));
    const open = planned.filter(({ state }) => !CLOSED.includes(state));
    const kind = open.some(({ main }) => main) ? 'now' : open.length === 0 ? 'closed'
      : open.every(({ dose, state }) => state !== 'awaiting' && state !== 'due' && ahead(dose, now)) ? 'later' : 'open';
    return { at, doses: planned, kind };
  });
}

/** The times that still have a medicine to take today (a full day's maximum is nothing to take). */
export const timesLeft = <T>(plan: TimeSlot<T>[]) => plan.filter(({ doses }) => doses.some(({ state, block }) =>
  state === 'due' || state === 'later' || state === 'empty' || (state === 'blocked' && block?.reason === 'too_soon')));
