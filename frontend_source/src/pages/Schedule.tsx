import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import DoseBadge from '../components/DoseBadge';
import DoseEmotionChip from '../components/DoseEmotionChip';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Card, { Panel } from '../components/ui/Card';
import { PageTitle } from '../components/ui/Heading';
import Icon from '../components/ui/Icon';
import { Empty, Failed, Loading } from '../components/ui/States';
import { DayPick } from '../components/ui/Week';
import { useNow } from '../hooks/useNow';
import { useOverdoseProtection } from '../hooks/useOverdoseProtection';
import { useTodayDoses, type TodayMedication } from '../hooks/useTodayDoses';
import { dayPart, dayPlan, type PlannedDose, type TimeSlot } from '../lib/day-plan';
import { doseAmount, doseWords } from '../lib/dose-words';
import { clockTime } from '../lib/doses';
import { getExpiryStatus } from '../lib/expiry';
import { PART_ICON } from '../lib/part-look';
import { isoDate } from '../lib/scan';
import { mealLine } from '../lib/when-words';

/** One medicine of a time: how much, what became of it today, and the way to its own times. */
function Medicine({ planned, today }: { planned: PlannedDose<TodayMedication>; today: boolean }) {
  const { t, i18n } = useTranslation();
  const { dose, state, canStart, main } = planned;
  const words = state === 'awaiting' ? { title: t('intake.pendingConfirmation'), help: t('today.doNotRepeat') } : doseWords(planned, t, i18n.language);
  const expiry = getExpiryStatus(dose.expiring);
  return (
    <Panel white>
      <h3 className="font-title text-title-md text-on-surface [overflow-wrap:anywhere]">{dose.name}</h3>
      <div className="flex flex-wrap items-center justify-between gap-x-gutter-sm">
        <p className="min-w-0 flex-[1_1_8rem] font-body text-body-md text-on-surface-variant [word-break:keep-all]">
          {[doseAmount(dose, t), mealLine(t, dose.schedule_time, dose.dose_form ?? 'solid_oral')].filter(Boolean).join(' · ')}
        </p>
        <Button look="link" to="/medications" state={{ times: dose.med_id }} end="chevron_right" aria-label={`${t('when.change')}: ${dose.name}`}
          className="-mx-gutter-sm -my-gutter-sm">{t('when.change')}</Button>
      </div>
      {today && state !== 'later' && (
        <div className="flex flex-col items-start gap-gutter-xs">
          <DoseBadge state={state} small>{words.title}</DoseBadge>
          {words.help && <p className="whitespace-pre-line font-body text-body-md text-on-surface [overflow-wrap:anywhere]">{words.help}</p>}
        </div>
      )}
      {dose.expiring && (
        <Badge tone="look" icon="warning" small className="self-start">
          {expiry.status === 'expired' ? t('medications.expiredOn', { date: expiry.iso })
            : expiry.daysLeft === 0 ? t('medications.expiresToday', { date: expiry.iso })
              : expiry.iso ? t('medications.expiresInDays', { days: expiry.daysLeft, date: expiry.iso }) : t('medications.useBefore', { date: dose.expiring })}
        </Badge>
      )}
      {dose.emotion?.dominant && (
        <div>
          <DoseEmotionChip dominant={dose.emotion.dominant} score={dose.emotion.score} occluded={dose.emotion.mostly_occluded} uncertain={dose.emotion.uncertain} />
        </div>
      )}
      {/* Only a dose the server would start now */}
      {today && canStart && (
        <Button look={main ? 'dose' : 'outlined'} icon="check_circle" to={`/intake?med=${dose.med_id}`} aria-label={`${t('intake.take')}: ${dose.name}`}
          className="mt-gutter-sm min-h-[56px] w-full">{t('intake.take')}</Button>
      )}
      {today && state === 'awaiting' && <Button icon="help" to="/today" className="mt-gutter-sm w-full">{t('today.answer')}</Button>}
    </Panel>
  );
}

/** A time of the day with its medicines. */
function Time({ slot, today, next }: { slot: TimeSlot<TodayMedication>; today: boolean; next: boolean }) {
  const { t } = useTranslation();
  const part = slot.at ? dayPart(slot.at) : null;
  return (
    <Card as="article" soft edge={next ? 'info' : 'none'}>
      <div className="flex flex-wrap items-center justify-between gap-x-gutter-sm">
        <h2 className="flex items-center gap-gutter-sm font-title text-title-lg text-on-surface">
          {part && <Icon name={PART_ICON[part]} className={`text-headline-md ${part === 'morning' ? 'text-primary' : 'text-tertiary'}`} />}
          {part ? t(`today.parts.${part}`) : t('today.noTime')}
        </h2>
        {slot.at && <span className="font-display text-display-lg-mobile tabular-nums text-primary">{clockTime(slot.at)}</span>}
      </div>
      {slot.doses.map((planned) => <Medicine key={planned.dose.id} planned={planned} today={today} />)}
    </Card>
  );
}

/** The timetable of one day. Only today's doses have a state: a later day says when, and nothing more. */
function Day({ date, today, onRetry }: { date: string; today: boolean; onRetry: () => void }) {
  const { t } = useTranslation();
  // Ticks, so a dose that becomes due while the page is open is offered without a reload.
  const now = useNow();
  const protection = useOverdoseProtection();
  const { medications, loading, failed } = useTodayDoses(date);
  if (loading) return <Loading />;
  if (failed) return <Failed title={t('schedule.failed')} onRetry={onRetry}>{today ? t('home.unknownHelp') : t('medications.failedHelp')}</Failed>;
  if (medications.length === 0) {
    return <Empty icon="schedule" title={t('schedule.noSchedule')} action={<Button icon="medication" to="/medications">{t('nav.medications')}</Button>} />;
  }
  const plan = dayPlan(medications, now, protection !== false);
  const next = today ? plan.find(({ kind }) => kind === 'now') ?? plan.find(({ kind }) => kind !== 'closed') : undefined;
  return (
    <>
      <p className="font-body text-body-md text-pretty text-on-surface-variant">{t('schedule.help', { count: plan.length })}</p>
      <div className="grid grid-cols-1 items-start gap-gutter-md lg:grid-cols-2">
        {plan.map((slot) => <Time key={slot.at ?? 'none'} slot={slot} today={today} next={slot === next} />)}
      </div>
      {medications.some(({ emotion }) => emotion?.dominant) && (
        <p className="font-body text-body-md text-on-surface-variant">{t('doseEmotion.disclaimer')}</p>
      )}
    </>
  );
}

/** Which medicines at which time, for today and the six days after it. */
export default function Schedule() {
  const { t, i18n } = useTranslation();
  const now = useNow();
  const [chosen, setChosen] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const today = isoDate(new Date(now));
  const date = chosen ?? today;
  const days = Array.from({ length: 7 }, (_, ahead) => {
    const day = new Date(now);
    day.setDate(day.getDate() + ahead);
    return {
      date: isoDate(day), number: day.getDate(),
      name: ahead === 0 ? t('schedule.today') : t('when.weekday', { day: t(`medications.weekday.${day.getDay() || 7}`) }),
      words: day.toLocaleDateString(i18n.language, { month: 'long', day: 'numeric', weekday: 'long' }),
    };
  });
  return (
    <div className="flex flex-col gap-gutter-md">
      <PageTitle>{t('schedule.title')}</PageTitle>
      <DayPick label={t('schedule.days')} days={days} value={date} onChange={setChosen} />
      <Day key={`${date} ${attempt}`} date={date} today={date === today} onRetry={() => setAttempt(attempt + 1)} />
    </div>
  );
}
