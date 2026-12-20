import { useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import DoseEmotionChip from './DoseEmotionChip';
import DoseMoodLine from './DoseMoodLine';
import Button from './ui/Button';
import Icon from './ui/Icon';
import Notice from './ui/Notice';
import { fetchDoseDetails, minutesFromSchedule, type DoseDetails, type FamilyAnswer } from '../lib/dose-details';
import { clockTime } from '../lib/doses';

const PHASES = ['before', 'during', 'after'] as const;

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="font-label text-label-md text-on-surface-variant">{label}</dt>
      <dd className="font-body text-body-lg text-on-surface">{children}</dd>
    </div>
  );
}

/** A taken dose, or one that waits for family, in plain sentences: when, how it was recorded, the AI's estimate,
 * family's answers, the mood and the video. Loads GET /api/history/intakes/{id} when opened (the Today page and the
 * Record). */
export default function TakenDoseDetails({ intakeId }: { intakeId: number }) {
  const { t, i18n } = useTranslation();
  const zh = i18n.language.startsWith('zh');
  const [details, setDetails] = useState<DoseDetails | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    fetchDoseDetails(intakeId)
      .then((value) => { if (active) { setDetails(value); setFailed(false); } })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [intakeId, attempt]);

  if (failed) {
    return (
      <Notice role="alert" icon="error" tone="error"
        action={<Button look="link" icon="refresh" onClick={() => { setFailed(false); setAttempt((n) => n + 1); }}>{t('doseDetails.retry')}</Button>}>
        {t('doseDetails.failed')}
      </Notice>
    );
  }
  if (!details) {
    return (
      <p role="status" className="flex items-center gap-gutter-sm font-body text-body-md text-on-surface-variant">
        <Icon name="progress_activity" className="animate-spin text-title-lg text-primary" />{t('doseDetails.loading')}
      </p>
    );
  }

  const minutes = minutesFromSchedule(details.scheduled_time, details.taken_at);
  const timing = minutes === null ? ''
    : minutes < -1 ? t('doseDetails.early', { minutes: -minutes })
    : minutes <= 1 ? t('doseDetails.onTime')
    : minutes < 60 ? t('doseDetails.late', { minutes })
    : t('doseDetails.lateHours', { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
  const recorded = details.recorded;
  const notes = recorded ? (zh ? recorded.notes_zh : recorded.notes_en) : [];
  const amount = details.units_taken ?? details.units_per_dose;
  const answer = (row: FamilyAnswer) => {
    const name = row.answered_by || t('doseDetails.someone');
    const time = clockTime(row.answered_at);
    if (row.answer === 'confirmed') return t('doseDetails.confirmed', { name, time });
    if (row.answer === 'denied') return t('doseDetails.denied', { name, time });
    if (row.answer === 'expired') return t('doseDetails.expired');
    return t('doseDetails.waiting');
  };
  const emotion = details.emotion;

  return (
    <dl className="flex flex-col gap-gutter-md [overflow-wrap:anywhere]">
      {details.taken_at && (
        <Row label={t('doseDetails.when')}>
          {t('doseDetails.takenAt', { time: clockTime(details.taken_at) })}{timing ? ` · ${timing}` : ''}
        </Row>
      )}
      {recorded && (
        <Row label={t('doseDetails.recordedBy')}>{zh ? recorded.method_zh : recorded.method_en}</Row>
      )}
      {recorded && (
        <Row label={t('doseDetails.aiEstimate')}>
          <span>{zh ? recorded.ai_zh : recorded.ai_en}</span>
          {notes.map((note) => <span key={note} className="block text-body-md text-on-secondary-container">{note}</span>)}
          {recorded.scored && (
            <span className="block text-body-md text-on-surface-variant">{zh ? recorded.footnote_zh : recorded.footnote_en}</span>
          )}
        </Row>
      )}
      {details.label_check && (
        <Row label={t('doseDetails.labelCheck')}>{zh ? details.label_check.zh : details.label_check.en}</Row>
      )}
      {amount !== null && details.status === 'taken' && (
        <Row label={t('doseDetails.amount')}>
          {t('doseDetails.amountTaken', { count: amount })}
          {details.pills_remaining !== null ? ` · ${t('doseDetails.left', { count: details.pills_remaining })}` : ''}
        </Row>
      )}
      {details.family.length > 0 && (
        <Row label={t('doseDetails.family')}>
          <ul className="flex flex-col gap-gutter-xs">
            {details.family.map((row) => (
              <li key={row.asked_at}>
                {t('doseDetails.asked', { time: clockTime(row.asked_at), reason: t(`doseDetails.reason.${row.reason}`) })}
                <span className="block">{answer(row)}</span>
              </li>
            ))}
          </ul>
        </Row>
      )}
      {(emotion?.dominant || emotion?.mood) && (
        <Row label={t('doseDetails.mood')}>
          {emotion.dominant && (
            <span className="flex flex-wrap gap-gutter-xs">
              <DoseEmotionChip dominant={emotion.dominant} score={emotion.score} occluded={emotion.mostly_occluded}
                uncertain={emotion.uncertain} notTaken={emotion.not_taken} />
              {emotion.phases && PHASES.map((phase) => {
                const value = emotion.phases?.[phase];
                return value?.dominant ? (
                  <DoseEmotionChip key={phase} dominant={value.dominant} score={value.score} occluded={value.occluded}
                    uncertain={value.uncertain} compact label={t(`doseEmotion.${phase}`)} />
                ) : null;
              })}
            </span>
          )}
          <DoseMoodLine mood={emotion.mood} />
          <span className="mt-gutter-xs block text-body-md text-on-surface-variant">{t('doseEmotion.disclaimer')}</span>
        </Row>
      )}
      {details.videos.length > 0 && (
        <Row label={t('doseDetails.video')}>
          <ul className="flex flex-col gap-gutter-xs">
            {details.videos.map((video) => (
              <li key={video.created_at}>
                {clockTime(video.created_at)} · {!video.sent ? t('doseDetails.videoNotSent')
                  : video.watched_by.length > 0
                    ? t('doseDetails.videoWatched', { names: video.watched_by.join(zh ? '、' : ', ') })
                    : t('doseDetails.videoSent')}
              </li>
            ))}
          </ul>
        </Row>
      )}
    </dl>
  );
}
