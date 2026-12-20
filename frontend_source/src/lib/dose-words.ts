import type { TFunction } from 'i18next';
import type { DoseState } from './day-plan';
import { blockLabel, blockMessage, clockTime, type DoseBlock, type DoseTiming } from './doses';

export interface DoseWords {
  /** The state in a few words. */
  title: string;
  /** What to do, or why; empty when the title says it all. */
  help: string;
}

/** "Taken", with the time it was really taken (from the first to the last of several): never the planned time, because
 *  the next dose may be counted from it. */
export function takenWords(doses: { taken_at: string | null }[], t: TFunction): string {
  const times = doses.filter((dose) => dose.taken_at).sort((a, b) => Date.parse(a.taken_at!) - Date.parse(b.taken_at!))
    .map((dose) => clockTime(dose.taken_at));
  if (times.length === 0) return t('intake.taken');
  const [first, last] = [times[0], times[times.length - 1]];
  return first === last ? t('today.takenAt', { time: first }) : t('today.takenBetween', { first, last });
}

/** What the Today page says about a dose. Wherever a second dose could follow, the words say not to take it. */
export function doseWords(
  { dose, state, block }: { dose: DoseTiming & { name: string; taken_at: string | null }; state: DoseState; block: DoseBlock | null },
  t: TFunction, language: string,
): DoseWords {
  switch (state) {
    case 'due':
      return { title: t('home.notTaken'), help: '' };
    case 'later':
      return { title: t('today.notYet'), help: block ? blockLabel(block, t) : '' };
    case 'awaiting':
      return { title: t('intake.pendingConfirmation'), help: `${t('dashboard.confirmHint')}\n${t('today.doNotRepeat')}` };
    case 'blocked':
    case 'missed':
      return block ? { title: blockLabel(block, t), help: blockMessage(block, dose, t, language) }
        : { title: t('intake.missed'), help: '' };
    case 'empty':
      return { title: t('intake.cannotTake'), help: '' };
    case 'taken':
      return { title: takenWords([dose], t), help: '' };
    case 'skipped':
      return { title: t('today.skipped'), help: '' };
    case 'unrecorded':
      return { title: t('record.state.unrecorded'), help: '' };
  }
}

/** The same for the Record: what became of a past dose. */
export function recordWords(dose: { status: string; taken_at: string | null }, t: TFunction): { state: DoseState; title: string } {
  switch (dose.status) {
    case 'taken':
      return { state: 'taken', title: takenWords([dose], t) };
    case 'skipped':
      return { state: 'skipped', title: t('today.skipped') };
    case 'missed':
      return { state: 'missed', title: t('record.state.missed') };
    case 'pending_confirmation':
      return { state: 'awaiting', title: t('record.state.awaiting') };
    default:
      return { state: 'unrecorded', title: t('record.state.unrecorded') };
  }
}

/** The medicines of a group (dose-groups.ts): every name that was not taken is written out; of many taken ones only the
 *  first, the others wait behind "Details". */
export function groupNames(state: DoseState, doses: { name: string }[], t: TFunction): string {
  const names = [...new Set(doses.map(({ name }) => name))];
  return state === 'taken' && names.length > 2 ? t('today.andMore', { name: names[0], count: names.length, more: names.length - 1 })
    : names.join(t('today.comma'));
}

/** "500mg · 1 pill each time"; the strength only when the name does not say it already. What is not swallowed, or not
 *  known, is counted in units; an amount nobody gave is left out. */
export function doseAmount(dose: { name: string; dosage: string | null; units_per_dose?: number; dose_form?: string | null }, t: TFunction): string {
  const each = dose.units_per_dose === undefined ? '' : dose.dose_form !== 'solid_oral' ? t('dashboard.unitsPerDose', { count: dose.units_per_dose })
    : dose.units_per_dose === 0.5 ? t('dashboard.halfPill') : t('dashboard.pillsPerDose', { count: dose.units_per_dose });
  return [dose.dosage && !dose.name.includes(dose.dosage) ? dose.dosage : '', each].filter(Boolean).join(' · ');
}
