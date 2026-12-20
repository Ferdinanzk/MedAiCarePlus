import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { fetchWithin } from '../lib/api-deadline';
import { getFaceAuthHeaders, getFaceSession } from '../lib/face-auth';
import type { DoseEmotion } from '../lib/dose-emotion';
import { CHANGED_SINCE } from '../lib/doses';
import type { DoseForm } from '../lib/scan';
import { normalizeScheduleTime, type ScheduleTime } from '../lib/when-taken';

const REFRESH_MS = 30_000;

export interface TodayMedication {
  id: number;
  med_id?: number;
  name: string;
  dosage: string | null;
  status: 'pending' | 'taken' | 'skipped' | 'missed' | 'pending_confirmation';
  scheduled_time: string | null;
  due_from: string | null;
  expires_at?: string | null;
  taken_at: string | null;
  pills_remaining: number;
  units_per_dose: number;
  dose_form?: DoseForm;
  /** The medicine's own times and its before/after meals mark. */
  schedule_time?: ScheduleTime | null;
  /** Facial expression while it was taken (a camera session's result), when there was one. */
  emotion?: DoseEmotion | null;
  /** The date on the medicine, when the server says that it is past or near (never a scanned course's last day). */
  expiring?: string | null;
}

interface RawMedItem {
  id?: number;
  med_id?: number;
  name?: string;
  dosage?: string | null;
  pills_remaining?: number;
  units_per_dose?: number | null;
  dose_form?: DoseForm;
  schedule_time?: unknown;
  status?: string;
  scheduled_time?: string | null;
  due_from?: string | null;
  expires_at?: string | null;
  taken_at?: string | null;
  emotion?: DoseEmotion | null;
  use_before?: string | null;
  use_before_warning?: string | null;
}

/**
 * Today's doses, for the first page and the Today page, or those of `date` (2026-12-21) for the timetable. Read again every 30 s and when the page is shown again, because
 * 小慈 records doses too: a page left open must not go on saying "not taken yet". `failed`: the last read did not work,
 * so `medications` may be old.
 */
export function useTodayDoses(date?: string) {
  const { t } = useTranslation();
  const [medications, setMedications] = useState<TodayMedication[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [actionError, setActionError] = useState('');
  const [busyDose, setBusyDose] = useState<number | null>(null);
  const latest = useRef(0);

  const refresh = useCallback(async () => {
    const read = ++latest.current;   // an older answer never replaces a newer one
    const headers: Record<string, string> = getFaceSession() ? getFaceAuthHeaders() : {};
    try {
      const { ok, status, body } = await fetchWithin(`/api/medications/today${date ? `?date=${date}` : ''}`, { headers });
      if (!ok) throw new Error(String(status));
      const medsData = body as RawMedItem[];
      const formatted = medsData.map((item: RawMedItem) => ({
        id: item.id ?? item.med_id ?? 0,
        med_id: item.med_id,
        name: item.name || '',
        dosage: item.dosage ?? null,
        pills_remaining: item.pills_remaining ?? 0,
        units_per_dose: item.units_per_dose ?? 1,
        dose_form: item.dose_form,
        schedule_time: normalizeScheduleTime(item.schedule_time),
        status: (item.status || 'pending') as TodayMedication['status'],
        scheduled_time: item.scheduled_time ?? null,
        due_from: item.due_from ?? null,
        // Undefined from an older server: doses.ts then works expiry out from the day's list.
        expires_at: item.expires_at,
        taken_at: item.taken_at ?? null,
        emotion: item.emotion ?? null,
        expiring: item.use_before_warning ? item.use_before ?? null : null,
      }));
      if (read !== latest.current) return;
      setMedications(formatted);
      setFailed(false);
    } catch {
      if (read === latest.current) setFailed(true);
    }
    if (read === latest.current) setLoading(false);
  }, [date]);

  useEffect(() => {
    const first = window.setTimeout(() => void refresh(), 0);
    const timer = window.setInterval(() => void refresh(), REFRESH_MS);
    const shown = () => { if (!document.hidden) void refresh(); };
    document.addEventListener('visibilitychange', shown);
    return () => {
      window.clearTimeout(first);
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', shown);
    };
  }, [refresh]);

  const skipDose = async (dose: TodayMedication) => {
    const authHeaders = getFaceAuthHeaders();
    setBusyDose(dose.id);
    setActionError('');
    try {
      const resp = await fetch(`/api/medications/intake/${dose.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json', ...authHeaders },
        body: JSON.stringify({ status: 'skipped' }),
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        setActionError(t(CHANGED_SINCE[body.detail] ?? 'dashboard.actionFailed'));
      }
      await refresh();
    } finally {
      setBusyDose(null);
    }
  };

  const confirmDose = async (dose: TodayMedication, answer: 'taken' | 'not_taken') => {
    const authHeaders = getFaceAuthHeaders();
    setBusyDose(dose.id);
    setActionError('');
    try {
      const resp = await fetch(`/api/medications/intake/${dose.id}/confirm`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders },
        body: JSON.stringify({ answer }),
      });
      if (!resp.ok) {
        setActionError(resp.status === 404 || resp.status === 409
          ? t('dashboard.confirmGone') : t('dashboard.actionFailed'));
      } else {
        const body = await resp.json();
        if (body.intk_ids.length === 0 && body.refused.length > 0) {
          setActionError(t('dashboard.confirmRefused'));
        }
      }
      await refresh();
    } catch {
      setActionError(t('dashboard.actionFailed'));
    } finally {
      setBusyDose(null);
    }
  };

  return { medications, loading, failed, refresh, actionError, busyDose, skipDose, confirmDose };
}
