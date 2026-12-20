import type { DoseState } from './day-plan.ts';
import { clockTime } from './doses.ts';

/** In one time: what was not taken first. */
const ORDER: DoseState[] = ['due', 'awaiting', 'blocked', 'empty', 'later', 'missed', 'unrecorded', 'skipped', 'taken'];

/**
 * Doses of the same time that became the same are said together, so that twelve medicines are a few lines (the closed
 * times of the Today page, the rows of the Record). Taken at two different times: each time says its own. Taken one
 * after another: one line, from the first to the last.
 */
export function doseGroups<T extends { taken_at: string | null }>(doses: T[], stateOf: (dose: T) => DoseState): { state: DoseState; doses: T[] }[] {
  return ORDER.flatMap((state) => {
    const same = doses.filter((dose) => stateOf(dose) === state)
      .sort((a, b) => Date.parse(a.taken_at ?? '') - Date.parse(b.taken_at ?? '') || 0);
    const clocks = [...new Set(same.map((dose) => clockTime(dose.taken_at)))];
    if (same.length === 0) return [];
    return clocks.length === 2 ? clocks.map((clock) => ({ state, doses: same.filter((dose) => clockTime(dose.taken_at) === clock) }))
      : [{ state, doses: same }];
  });
}
