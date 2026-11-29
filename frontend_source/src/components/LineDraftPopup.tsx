import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { MessageCircle } from 'lucide-react';
import { getFaceToken } from '../lib/face-auth';
import { useNow } from '../hooks/useNow';
import {
  forgetWantedLineDraft, lineDraftRows, timeLeft, wantedLineDraft, type LineDraftRow,
} from '../lib/line-drafts';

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
    const token = getFaceToken();
    lineDraftRows(token ? { Authorization: `Bearer ${token}` } : {}).then((rows) => {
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
    <div className="fixed inset-0 bg-black/50 z-[60] flex items-center justify-center p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="line-draft-popup-title"
        aria-describedby="line-draft-popup-body"
        onKeyDown={(e) => {
          if (e.key === 'Escape') later();
        }}
        className="bg-white rounded-2xl w-full max-w-sm shadow-2xl p-5 space-y-4"
      >
        <div className="flex items-start gap-3">
          <div className="w-10 h-10 rounded-full bg-green-50 flex items-center justify-center shrink-0">
            <MessageCircle className="w-5 h-5 text-green-600" />
          </div>
          <div className="space-y-1">
            <h2 id="line-draft-popup-title" className="text-lg font-bold text-gray-900">
              {t('linePopup.title', { count: row.count })}
            </h2>
            <p id="line-draft-popup-body" className="text-base text-gray-600">{t('linePopup.body')}</p>
            {left && (
              <p className="text-sm text-gray-500">{t('linePopup.timeLeft', left)}</p>
            )}
          </div>
        </div>
        <div className="flex gap-3">
          <button
            autoFocus
            onClick={() => navigate(`/scan?line=${encodeURIComponent(row.id)}`)}
            className="flex-1 py-3 bg-[#0057B8] text-white text-base rounded-xl font-medium hover:bg-[#003D82] active:scale-95 transition-all touch-target-large"
          >
            {t('linePopup.review')}
          </button>
          <button
            onClick={later}
            className="flex-1 py-3 bg-gray-100 text-gray-700 text-base rounded-xl font-medium hover:bg-gray-200 active:scale-95 transition-all touch-target-large"
          >
            {t('linePopup.later')}
          </button>
        </div>
      </div>
    </div>
  );
}
