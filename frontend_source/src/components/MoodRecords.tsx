import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { percent } from '../lib/dose-emotion';
import { clockTime } from '../lib/doses';
import { getFaceAuthHeaders } from '../lib/face-auth';
import Button from './ui/Button';
import Icon from './ui/Icon';
import Notice from './ui/Notice';

const STEP = 5;

interface EmotionRecord {
  id: number;
  emotion_type: string;
  emotion_score: number;
  recorded_at: string;
}

/** The expression readings of every camera session, the newest few first. Read when it is opened. */
export default function MoodRecords() {
  const { t, i18n } = useTranslation();
  const [records, setRecords] = useState<EmotionRecord[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [shown, setShown] = useState(STEP);

  useEffect(() => {
    let active = true;
    fetch('/api/history/emotions', { headers: getFaceAuthHeaders() })
      .then((response) => (response.ok ? response.json() : Promise.reject(new Error(String(response.status)))))
      .then((items: EmotionRecord[]) => { if (active) { setRecords(items); setFailed(false); } })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [attempt]);

  if (failed) {
    return (
      <Notice role="alert" icon="error" tone="error"
        action={<Button look="link" icon="refresh" onClick={() => { setFailed(false); setAttempt((n) => n + 1); }}>{t('home.tryAgain')}</Button>}>
        {t('insights.failed')}
      </Notice>
    );
  }
  if (records === null) {
    return (
      <p role="status" className="flex items-center gap-gutter-sm font-body text-body-md text-on-surface-variant">
        <Icon name="progress_activity" className="animate-spin text-title-lg text-primary" />{t('common.loading')}
      </p>
    );
  }
  if (records.length === 0) return <p className="font-body text-body-md text-on-surface">{t('history.noEmotionRecords')}</p>;
  return (
    <div className="flex flex-col gap-gutter-sm">
      <p className="font-body text-body-md text-on-surface-variant">{t('doseEmotion.disclaimer')}</p>
      <ul className="divide-y divide-outline-variant/60">
        {records.slice(0, shown).map((record) => (
          <li key={record.id} className="flex flex-wrap items-baseline justify-between gap-x-gutter-md py-gutter-sm text-on-surface">
            <span className="font-body text-body-lg tabular-nums">
              {new Date(record.recorded_at).toLocaleDateString(i18n.language, { month: 'long', day: 'numeric' })} {clockTime(record.recorded_at)}
            </span>
            <span className="font-label text-label-lg">{t(`emotion.${record.emotion_type.toLowerCase()}`)} {percent(record.emotion_score)}%</span>
          </li>
        ))}
      </ul>
      {records.length > shown && (
        <Button end="expand_more" onClick={() => setShown(shown + STEP)}>
          {t('record.more', { count: Math.min(STEP, records.length - shown) })}
        </Button>
      )}
    </div>
  );
}
