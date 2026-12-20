import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { clockTime } from '../lib/doses';
import { getLineReminders, type LineReminders } from '../lib/line-admin-api';
import Notice from './ui/Notice';

const REFRESH_MS = 60_000;

export function formatSince(since: string | null, language: string): string {
  if (!since) return '';
  const date = new Date(since);
  return Number.isNaN(date.getTime()) ? ''
    : `${date.toLocaleDateString(language, { month: 'long', day: 'numeric' })} ${clockTime(since)}`;
}

/** A notice while the admin has paused LINE medication reminders: on the first page also what goes on (`full`). Errors show
 *  nothing. */
export default function LinePausedBanner({ full = false }: { full?: boolean }) {
  const { t, i18n } = useTranslation();
  const [state, setState] = useState<LineReminders | null>(null);

  useEffect(() => {
    let alive = true;
    const read = () => getLineReminders().then(next => { if (alive) setState(next); }, () => { if (alive) setState(null); });
    void read();
    const timer = setInterval(() => void read(), REFRESH_MS);
    return () => { alive = false; clearInterval(timer); };
  }, []);

  if (!state?.paused) return null;
  return (
    <Notice role="status" icon="notifications_paused">
      {t('lineAdmin.banner', { time: formatSince(state.since, i18n.language) })}{full && t('lineAdmin.bannerMore')}
    </Notice>
  );
}
