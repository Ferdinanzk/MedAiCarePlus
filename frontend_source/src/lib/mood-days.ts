import type { EmotionClass, MedicationEmotion } from './dose-emotion';
import { isoDate } from './scan.ts';

/** One row of /api/emotion/history. */
export interface EmotionRecord {
  id: number;
  emotion_type: string;
  emotion_score: number;
  recorded_at: string;
  /** That day in the patient's time zone (YYYY-MM-DD). */
  day: string;
  /** The patient noted it; false: the camera's reading, stored as it recorded a dose. */
  own: boolean;
  /** The dose a camera reading belongs to (null once that dose was undone). */
  intk_id: number | null;
}

/** The server's stored name ('Happy') as the class the app's words and faces use. */
export const moodOf = (type: string) => type.toLowerCase() as EmotionClass;

/** A day with readings: the moods the patient noted and the ones the camera and the voice suggested, each the most
 *  frequent first. At least one of the two has something. */
export interface MoodDay {
  /** YYYY-MM-DD. */
  day: string;
  said: EmotionClass[];
  looked: EmotionClass[];
}

/** The one mood a day stands for: what the patient said counts before any estimate. */
export const moodOfDay = ({ said, looked }: MoodDay): EmotionClass => said[0] ?? looked[0];

/** The days the page talks about: the newest ones with a reading, none older than a month. */
export const DAYS_SHOWN = 7;
const RECENT_DAYS = 30;
/** With fewer days than this the page does not say how it has been in general. */
const ENOUGH_DAYS = 3;

/** What one dose says about the mood: face, voice and words together when the server put them together, else the face,
 *  unless the server marked that reading as less reliable (the same rule as its Insights). Null: nothing clear. */
export function doseMood(item: MedicationEmotion): EmotionClass | null {
  return item.mood?.label ?? (item.mostly_occluded || item.uncertain ? null : item.dominant);
}

/** The moods of `readings` (newest first), the most frequent first; a tie goes to the one seen last. */
function byFrequency(readings: { mood: EmotionClass }[]): EmotionClass[] {
  const counts = new Map<EmotionClass, number>();
  for (const { mood } of readings) counts.set(mood, (counts.get(mood) ?? 0) + 1);
  // A Map keeps its insertion order and the sort is stable, which settles a tie.
  return [...counts].sort((a, b) => b[1] - a[1]).map(([mood]) => mood);
}

/** Every day with a reading, newest first. A dose the camera recorded is in both lists: its history row is left out
 *  when that dose is in `doses`, never by its time, so nothing the patient noted is ever dropped. */
export function moodDays(records: EmotionRecord[], doses: MedicationEmotion[]): MoodDay[] {
  const listed = new Set(doses.map(dose => dose.intk_id));
  const readings = [
    ...records.filter(record => record.own || record.intk_id === null || !listed.has(record.intk_id))
      .map(record => ({ at: record.recorded_at, day: record.day, own: record.own, mood: moodOf(record.emotion_type) })),
    ...doses.flatMap(dose => {
      const mood = doseMood(dose);
      return mood ? [{ at: dose.resolved_at, day: dose.day, own: false, mood }] : [];
    }),
  ].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));

  return [...new Set(readings.map(reading => reading.day))].map(day => {
    const here = readings.filter(reading => reading.day === day);
    return { day, said: byFrequency(here.filter(reading => reading.own)), looked: byFrequency(here.filter(reading => !reading.own)) };
  });
}

/** The newest days of the last month, at most DAYS_SHOWN. */
export function recentDays(days: MoodDay[], now = new Date()): MoodDay[] {
  const first = new Date(now.getFullYear(), now.getMonth(), now.getDate() - RECENT_DAYS);
  return days.filter(({ day }) => day >= isoDate(first)).slice(0, DAYS_SHOWN);
}

export type MoodSummary =
  | { kind: 'none' }
  | { kind: 'few'; count: number }
  /** One mood on more than half of the days; `sad`: how many other days looked sad. */
  | { kind: 'mostly'; mood: EmotionClass; sad: number }
  | { kind: 'mixed'; sad: number };

/** The one sentence of the page, over the days it shows. */
export function moodSummary(days: MoodDay[]): MoodSummary {
  if (days.length === 0) return { kind: 'none' };
  if (days.length < ENOUGH_DAYS) return { kind: 'few', count: days.length };
  const count = (mood: EmotionClass) => days.filter(day => moodOfDay(day) === mood).length;
  const sad = count('sad');
  const top = days.map(moodOfDay).reduce((best, mood) => (count(mood) > count(best) ? mood : best));
  return count(top) * 2 > days.length ? { kind: 'mostly', mood: top, sad: top === 'sad' ? 0 : sad } : { kind: 'mixed', sad };
}
