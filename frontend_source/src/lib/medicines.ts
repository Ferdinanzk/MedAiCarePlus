// medicines.ts: a medicine as GET /api/medications gives it, for "My medicines" (list, form, refill).
import type { DoseForm } from './scan';
import { normalizeScheduleTime, type ScheduleTime } from './when-taken';

export interface Medication {
  id: number;
  name: string;
  dosage: string | null;
  total_pills: number;
  pills_remaining: number;
  instructions: string | null;
  warning: string | null;
  pill_description: string | null;
  use_before: string | null;
  schedule_time: ScheduleTime | null;
  is_active: boolean;
  dose_form?: DoseForm;
  units_per_dose?: number;
  days_left?: number | null;
  run_out_date?: string | null;
  /** Overdose protection limits; null = the default from the schedule. */
  min_interval_minutes?: number | null;
  max_daily_doses?: number | null;
  /** What the scan read (pharmacy, dates…). course_end equal to use_before: that date ends the course, not an expiry. */
  prescription_meta?: Record<string, unknown> | null;
}

/** prescription_meta as an object: asyncpg returns JSONB as text. */
function parseMeta(value: unknown): Record<string, unknown> | null {
  let candidate = value;
  if (typeof candidate === 'string') {
    try {
      candidate = JSON.parse(candidate);
    } catch {
      return null;
    }
  }
  return candidate && typeof candidate === 'object' && !Array.isArray(candidate)
    ? candidate as Record<string, unknown>
    : null;
}

type Row = Omit<Medication, 'schedule_time' | 'prescription_meta'> & { schedule_time?: unknown; prescription_meta?: unknown };

export const medicationOf = (row: Row): Medication => ({
  ...row, schedule_time: normalizeScheduleTime(row.schedule_time), prescription_meta: parseMeta(row.prescription_meta),
});

/** 30 -> "30", 29.5 -> "29.5" */
export const amount = (value: number | null | undefined) => String(Math.round(Number(value ?? 0) * 100) / 100);

/** Minutes as the hours the form takes: 90 -> "1.5". */
export const hours = (minutes: number) => amount(minutes / 60);
