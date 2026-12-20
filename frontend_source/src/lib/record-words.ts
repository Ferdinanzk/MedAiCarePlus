// record-words.ts: how the Record names its days and says how they went. What a day is, is record.ts's.
import type { TFunction } from 'i18next';
import { countDays, dateOf, type DayCounts, type DayState } from './record';
import { isoDate } from './scan';

/** 12月17日（週四）. */
export function dayTitle(iso: string, t: TFunction, language: string): string {
  const date = dateOf(iso);
  return t('record.date', { date: date.toLocaleDateString(language, { month: 'long', day: 'numeric' }),
    weekday: date.toLocaleDateString(language, { weekday: 'short' }) });
}

/** The same in the list, where the newest two are called today and yesterday. */
export function listTitle(iso: string, t: TFunction, language: string): string {
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);
  const key = iso === isoDate(new Date()) ? 'record.today' : iso === isoDate(yesterday) ? 'record.yesterday' : '';
  const title = dayTitle(iso, t, language);
  return key ? t(key, { day: title }) : title;
}

/** A day's button, for a screen reader: the whole date, and what its mark means. */
export function dayWords(iso: string, state: DayState, t: TFunction, language: string): string {
  const date = dateOf(iso).toLocaleDateString(language, { month: 'long', day: 'numeric', weekday: 'long' });
  return state === 'none' ? date : `${date}: ${t(`record.day.${state}`)}`;
}

/** GET /api/history/summary */
export interface Summary {
  due: number;
  taken: number;
  missed: number;
  adherence: number | null;
  streak_days: number;
  days: DayCounts[];
}

/** The percentage as it is said: cut off, not rounded up, so that only "everything taken" is 100. */
export const wholePercent = (adherence: number | null) => Math.floor(adherence ?? 0);

/** "Did the medicines go well?" in one sentence. It is about days that are over, and says so; today has its own line. */
export function recordSentence({ due, days }: Summary, end: string, today: string, t: TFunction): string {
  const past = days.filter((counts) => counts.due > 0 && counts.day !== today).length;
  const all = countDays(days, today).all;
  const when = end >= today ? t('record.upToYesterday') : t('record.inTheseDates');
  return due === 0 ? t('record.none')
    : past === 0 ? t('record.firstDay')
      : all === past ? t('record.everyDay', { when, count: past })
        : all === 0 ? t('record.noFullDay', { when }) : t('record.fullDays', { when, count: past, full: all });
}
