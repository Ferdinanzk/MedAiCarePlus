import { call } from './reachy-api';
import type { DoseEmotion, DoseEmotionPhases } from './dose-emotion';

export type FamilyReason = 'uncertain_detection' | 'unsupported_dose' | 'degraded' | 'auto_record_off' | 'patient_claim';

/** One family request on LINE for this dose (dose_confirmation). */
export interface FamilyAnswer {
  asked_at: string;
  reason: FamilyReason;
  /** null while family has not answered yet. */
  answer: 'confirmed' | 'denied' | 'expired' | null;
  answered_at: string | null;
  answered_by: string | null;
}

/** How the dose was recorded and the AI's estimate, in the words family get on LINE (both languages). */
export interface DoseRecorded {
  method_zh: string;
  method_en: string;
  ai_zh: string;
  ai_en: string;
  notes_zh: string[];
  notes_en: string[];
  /** A percentage was given, so the footnote (the AI cannot see the pill) applies. */
  scored: boolean;
  footnote_zh: string;
  footnote_en: string;
}

/** GET /api/history/intakes/{id}: one of the patient's doses in detail. */
export interface DoseDetails {
  id: number;
  medication_name: string;
  dosage: string | null;
  dose_form: string | null;
  status: string;
  scheduled_time: string | null;
  taken_at: string | null;
  detection_method: string | null;
  units_per_dose: number | null;
  units_taken: number | null;
  pills_remaining: number | null;
  /** Only for a dose that is taken now. */
  recorded: DoseRecorded | null;
  label_check: { zh: string; en: string } | null;
  family: FamilyAnswer[];
  emotion: (DoseEmotion & { phases: DoseEmotionPhases | null }) | null;
  videos: { source: 'browser' | 'reachy'; created_at: string; sent: boolean; watched_by: string[] }[];
}

export const fetchDoseDetails = (intakeId: number) =>
  call<DoseDetails>(`/api/history/intakes/${intakeId}`, { cache: 'no-store' });

/** Minutes from the dose's time to when it was taken (negative: early); null without both times. */
export function minutesFromSchedule(scheduled: string | null, taken: string | null): number | null {
  if (!scheduled || !taken) return null;
  return Math.round((new Date(taken).getTime() - new Date(scheduled).getTime()) / 60000);
}
