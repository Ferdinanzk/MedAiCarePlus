import { isoDate } from './scan.ts';

/** One day of GET /api/history/summary: the due doses by what became of them. */
export interface DayCounts {
  day: string;
  due: number;
  taken: number;
  missed: number;
  skipped: number;
  /** Waiting for family to confirm. */
  awaiting: number;
  /** Still pending more than an hour after its time: nobody knows. */
  overdue: number;
}

/** A day's one mark in the calendar. `today` is never judged: the day is not over. */
export type DayState = 'all' | 'missed' | 'awaiting' | 'unrecorded' | 'skipped' | 'today' | 'none';
export const JUDGED = ['all', 'missed', 'awaiting', 'unrecorded', 'skipped'] as const;

export function dayState(counts: DayCounts | undefined, day: string, today: string): DayState {
  if (day === today) return 'today';
  if (!counts?.due) return 'none';
  if (counts.missed) return 'missed';
  if (counts.awaiting) return 'awaiting';
  if (counts.overdue) return 'unrecorded';
  return counts.skipped ? 'skipped' : 'all';
}

/** How many past days have each mark. */
export function countDays(days: DayCounts[], today: string): Record<DayState, number> {
  const counts: Record<DayState, number> = { all: 0, missed: 0, awaiting: 0, unrecorded: 0, skipped: 0, today: 0, none: 0 };
  for (const day of days) counts[dayState(day, day.day, today)] += 1;
  return counts;
}

/** A calendar day ("2026-12-19") as a local date. */
export function dateOf(iso: string): Date {
  const [year, month, day] = iso.split('-').map(Number);
  return new Date(year, month - 1, day);
}

/** The calendar's days (weeks from Monday) from the week of `start` to the week of `end`; days outside are null. */
export function calendarDays(start: string, end: string): (string | null)[] {
  const cursor = dateOf(start);
  cursor.setDate(cursor.getDate() - ((cursor.getDay() + 6) % 7));
  const days: (string | null)[] = [];
  while (isoDate(cursor) <= end || days.length % 7) {
    const iso = isoDate(cursor);
    days.push(iso >= start && iso <= end ? iso : null);
    cursor.setDate(cursor.getDate() + 1);
  }
  return days;
}

/** Every day from `start` to `end`. */
export const everyDay = (start: string, end: string): string[] => calendarDays(start, end).filter((iso) => iso !== null);
