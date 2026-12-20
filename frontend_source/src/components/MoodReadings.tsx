import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import DoseMoodLine from './DoseMoodLine';
import { OUTCOME_STATUSES, percent, type MedicationEmotion } from '../lib/dose-emotion';
import { moodOf, type EmotionRecord } from '../lib/mood-days';
import { moodLook } from '../lib/mood-look';
import Button from './ui/Button';
import { Fact, Panel } from './ui/Card';
import FoldCard from './ui/FoldCard';

const PHASES = ['before', 'during', 'after'] as const;
/** How many of each list show before "show all". */
const FEW = 5;

/** Every reading behind the mood page, folded away: the camera's around each recent dose, and the single records. */
export default function MoodReadings({ doses, records }: { doses: MedicationEmotion[]; records: EmotionRecord[] }) {
  const { t, i18n } = useTranslation();
  const [all, setAll] = useState<{ doses?: boolean; records?: boolean }>({});
  const when = (value: string) => new Date(value).toLocaleString(i18n.language,
    { month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

  // The outcome is how the camera session left the dose; when the dose changed since (an undo, family's answer),
  // its status now is shown beside it, with the History page's words.
  const changedStatus = (item: MedicationEmotion) => {
    if ((OUTCOME_STATUSES[item.outcome] ?? []).includes(item.status)) return null;
    if (item.status === 'pending_confirmation') return t('intake.pendingConfirmation');
    if (item.status === 'pending') return t('history.notRecorded');
    return t(`intake.${item.status}`);
  };

  const showAll = (key: 'doses' | 'records', count: number) => count > FEW && !all[key] && (
    <Button end="expand_more" onClick={() => setAll({ ...all, [key]: true })}>{t('emotion.showAll', { count })}</Button>
  );

  return (
    <FoldCard icon="fact_check" title={t('emotion.readings')}>
      <div className="flex flex-col gap-gutter-lg font-body text-body-md text-on-surface">
        {doses.length > 0 && (
          <div className="flex flex-col gap-gutter-sm">
            <h3 className="font-title text-title-md">{t('doseEmotion.title')}</h3>
            <p className="text-on-surface-variant">{t('doseEmotion.disclaimer')}</p>
            <ul className="flex flex-col gap-gutter-sm">
              {(all.doses ? doses : doses.slice(0, FEW)).map(item => {
                const now = changedStatus(item);
                return (
                  <li key={item.id}>
                    <Panel>
                      <p className="font-title text-title-md [overflow-wrap:anywhere]">{item.med_name}</p>
                      <p className="tabular-nums text-on-surface-variant">
                        {when(item.scheduled_time)}{' · '}{t(`doseEmotion.outcome.${item.outcome}`)}
                        {now && <>{' · '}{t('doseEmotion.statusNow', { status: now })}</>}
                      </p>
                      <Fact icon={item.dominant ? moodLook(item.dominant).icon : 'help'}>
                        <p>
                          {item.dominant
                            ? t('doseEmotion.chipLabel', { emotion: t(`emotion.${item.dominant}`), percent: percent(item.score) })
                            : t('doseEmotion.none')}
                        </p>
                        {item.phases && PHASES.map(phase => {
                          const value = item.phases?.[phase];
                          if (!value?.dominant) return null;
                          const mark = value.occluded ? t('doseEmotion.coveredShort') : value.uncertain ? t('doseEmotion.uncertainShort') : '';
                          return (
                            <p key={phase} className="text-on-surface-variant">
                              {t('emotion.phase', { phase: t(`doseEmotion.${phase}`), mood: t(`emotion.${value.dominant}`), percent: percent(value.score) })}
                              {mark && ` · ${mark}`}
                            </p>
                          );
                        })}
                        {item.occluded_share != null && item.occluded_share > 0 && (
                          <p>{item.mostly_occluded ? t('doseEmotion.mostlyCovered') : t('doseEmotion.coveredShare', { percent: percent(item.occluded_share) })}</p>
                        )}
                        {item.dominant && item.uncertain && <p>{t('doseEmotion.uncertain')}</p>}
                        <DoseMoodLine mood={item.mood} />
                      </Fact>
                    </Panel>
                  </li>
                );
              })}
            </ul>
            {showAll('doses', doses.length)}
          </div>
        )}
        {records.length > 0 && (
          <div className="flex flex-col gap-gutter-sm">
            <h3 className="font-title text-title-md">{t('emotion.records')}</h3>
            <ul className="divide-y divide-outline-variant/40 rounded-lg bg-surface-container-low px-gutter-md">
              {(all.records ? records : records.slice(0, FEW)).map(record => (
                <li key={record.id} className="flex flex-wrap items-baseline justify-between gap-x-gutter-md py-gutter-sm">
                  <span className="tabular-nums text-on-surface-variant">{when(record.recorded_at)}{' · '}{t(record.own ? 'emotion.own' : 'emotion.byCamera')}</span>
                  <span className="font-label text-label-md">{t(`emotion.${moodOf(record.emotion_type)}`)} {percent(record.emotion_score)}%</span>
                </li>
              ))}
            </ul>
            {showAll('records', records.length)}
          </div>
        )}
      </div>
    </FoldCard>
  );
}
