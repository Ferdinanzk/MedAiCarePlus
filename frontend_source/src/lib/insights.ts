import { call } from './reachy-api';
import type { EmotionClass } from './dose-emotion';

/** The expression groups of the Insights area (app/services/insights.py MOODS): angry, disgust and surprise are
 * folded into "other". */
export const MOODS = ['neutral', 'sad', 'happy', 'fear', 'other'] as const;
export type Mood = typeof MOODS[number];
export type Period = 'morning' | 'midday' | 'evening' | 'night';

export interface InsightGroup {
  taken: number;
  missed: number;
  skipped: number;
  /** Waiting for family to confirm. */
  awaiting: number;
  /** Still pending more than an hour after its time. */
  overdue: number;
  due: number;
  adherence: number | null;
  /** Clear expression readings while the dose was taken, by group. */
  moods: Record<Mood, number>;
  readings: number;
}

export interface InsightDay extends InsightGroup { day: string; weekday: number }
export interface InsightWeekday extends InsightGroup { weekday: number }
export interface InsightPeriod extends InsightGroup { period: Period }

export type Insight =
  | { kind: 'mood'; group: 'weekday'; key: number; emotion: Mood; count: number; total: number; other_count: number; other_total: number }
  | { kind: 'mood'; group: 'period'; key: Period; emotion: Mood; count: number; total: number; other_count: number; other_total: number }
  | { kind: 'missed'; group: 'weekday'; key: number; count: number; total: number; other_count: number; other_total: number }
  | { kind: 'missed'; group: 'period'; key: Period; count: number; total: number; other_count: number; other_total: number }
  | { kind: 'mostly'; emotion: Mood; count: number; total: number };

/** One due dose of the range, for the drill-down. `at` is the local time ("2026-10-10T20:00", no offset); `mood` is its
 * clear reading's group (what the charts count), `emotion`/`score`/`unsure` the reading as the dose chip shows it. */
export interface InsightDose {
  id: number | null;
  at: string;
  weekday: number;
  period: Period;
  medicine: string | null;
  status: 'taken' | 'missed' | 'skipped' | 'awaiting' | 'overdue';
  mood: Mood | null;
  emotion: EmotionClass | null;
  score: number | null;
  unsure: boolean;
}

/** GET /api/history/insights */
export interface Insights {
  doses: InsightDose[];
  start: string;
  end: string;
  range_days: number;
  streak_days: number;
  totals: InsightGroup;
  days: InsightDay[];
  /** ISO weekdays, 1 = Monday. */
  weekdays: InsightWeekday[];
  periods: InsightPeriod[];
  insights: Insight[];
}

export const fetchInsights = (days: number) =>
  call<Insights>(`/api/history/insights?days=${days}`, { cache: 'no-store' });

/** A weekday's name in the page's language (1 = Monday), from a known Monday. */
export function weekdayName(weekday: number, language: string, width: 'long' | 'short' | 'narrow' = 'long'): string {
  const date = new Date(2026, 0, 4 + weekday);   // 5 Jan 2026 is a Monday
  return new Intl.DateTimeFormat(language, { weekday: width }).format(date);
}
