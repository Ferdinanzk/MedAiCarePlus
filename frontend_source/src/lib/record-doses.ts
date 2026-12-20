// record-doses.ts: the doses behind the Record, from GET /api/history/intakes.
import type { DoseEmotion } from './dose-emotion';
import { getFaceAuthHeaders } from './face-auth';
import { isoDate } from './scan';

/** The most rows the server gives at once. */
const PAGE = 200;

export interface IntakeRecord {
  id: number;
  medication_name: string;
  dosage: string | null;
  status: string;
  scheduled_time: string;
  taken_at: string | null;
  emotion?: DoseEmotion | null;
}

/** Every dose of these days, however many pages it takes. */
export async function readDoses(start: string, end: string): Promise<IntakeRecord[]> {
  const doses: IntakeRecord[] = [];
  for (;;) {
    const response = await fetch(`/api/history/intakes?start=${start}&end=${end}&limit=${PAGE}&offset=${doses.length}`,
      { headers: getFaceAuthHeaders() });
    if (!response.ok) throw new Error(String(response.status));
    const page = await response.json() as { items: IntakeRecord[]; has_more: boolean };
    doses.push(...page.items);
    if (!page.has_more || page.items.length === 0) return doses;
  }
}

/** The day a dose was planned for, in this phone's time. */
export const dayOf = (dose: IntakeRecord) => isoDate(new Date(dose.scheduled_time));
