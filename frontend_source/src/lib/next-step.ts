import { blockOf, dueDose, isDue, isOpen, nextDose, type DoseBlock, type DoseTiming } from './doses.ts';

/** The one thing the first page tells the patient now. */
export type NextStep<T> =
  | { kind: 'due'; dose: T; block: DoseBlock | null; others: number }
  | { kind: 'awaiting'; dose: T }
  | { kind: 'later'; dose: T }
  | { kind: 'done' }
  | { kind: 'none' };

/**
 * A dose to take now comes first, then one that waits for "was it taken?", then the next one of the day. Which dose is
 * due is `doses.dueDose`'s decision, the same as Take Now's. `others`: how many more doses can be taken at this moment.
 */
export function nextStep<T extends DoseTiming>(doses: T[], now = Date.now(), protection = true): NextStep<T> {
  if (doses.length === 0) return { kind: 'none' };
  const due = dueDose(doses, now, protection);
  if (due) {
    const others = doses.filter(dose => dose !== due && isOpen(dose) && isDue(dose, now)
      && blockOf(dose, doses, now, protection) === null).length;
    return { kind: 'due', dose: due, block: blockOf(due, doses, now, protection), others };
  }
  const awaiting = doses.find(dose => dose.status === 'pending_confirmation');
  if (awaiting) return { kind: 'awaiting', dose: awaiting };
  const later = nextDose(doses, now);
  return later ? { kind: 'later', dose: later } : { kind: 'done' };
}

/** The last dose recorded as taken today, to answer "have I taken it already?". */
export function lastTaken<T extends { status: string; taken_at: string | null }>(doses: T[]): T | undefined {
  return doses.filter(dose => dose.status === 'taken' && dose.taken_at)
    .sort((a, b) => Date.parse(b.taken_at as string) - Date.parse(a.taken_at as string))[0];
}
