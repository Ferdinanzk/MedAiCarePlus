import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { getFaceAuthHeaders } from '../lib/face-auth';
import { useNow } from '../hooks/useNow';
import {
  forgetWantedLineDraft, lineDraftRows, timeLeft, wantedLineDraft, type LineDraftRow,
} from '../lib/line-drafts';
import Button from './ui/Button';
import Dialog from './ui/Dialog';

const LATER_KEY = 'medcare.lineDraftLater';

/** The lists the patient answered "Later" to in this browser session (they stay on the Scan page). */
function laterIds(): string[] {
  try {
    const ids: unknown = JSON.parse(sessionStorage.getItem(LATER_KEY) ?? '[]');
    return Array.isArray(ids) ? ids.filter((id): id is string => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

/** On the dashboard: a small dialog when medicines read from a LINE photo wait to be checked and saved. */
export default function LineDraftPopup() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [row, setRow] = useState<LineDraftRow | null>(null);
  const now = useNow();

  useEffect(() => {
    let alive = true;
    lineDraftRows(getFaceAuthHeaders()).then((rows) => {
      const later = laterIds();
      const wanted = wantedLineDraft();
      // The list LINE's "Open the app" button asked for (even one put off before), else the newest not put off.
      const waiting = rows.find((r) => r.id === wanted) ?? rows.find((r) => !later.includes(r.id));
      if (alive && waiting) setRow(waiting);
    });
    return () => {
      alive = false;
    };
  }, []);

  if (!row) return null;
  const left = timeLeft(row.expires_at, now);

  const later = () => {
    try {
      sessionStorage.setItem(LATER_KEY, JSON.stringify([...laterIds(), row.id]));
    } catch {
      // Private mode: the dialog comes back on the next visit to the dashboard, which is fine.
    }
    forgetWantedLineDraft();
    setRow(null);
  };

  return (
    <Dialog title={t('linePopup.title', { count: row.count })} icon="mark_chat_unread" onClose={later} buttons={(
      <>
        <Button onClick={later}>{t('linePopup.later')}</Button>
        <Button look="filled" data-first onClick={() => navigate(`/scan?line=${encodeURIComponent(row.id)}`)}>{t('linePopup.review')}</Button>
      </>
    )}>
      <p>{t('linePopup.body')}</p>
      {left && <p className="mt-gutter-sm text-body-md">{t('linePopup.timeLeft', left)}</p>}
    </Dialog>
  );
}
