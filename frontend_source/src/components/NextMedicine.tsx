import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { dayPart, dayPlan, timesLeft } from '../lib/day-plan';
import { DOSE_LOOK } from '../lib/dose-look';
import { doseWords } from '../lib/dose-words';
import { blockLabel, blockMessage, blockOf, clockTime } from '../lib/doses';
import { lastTaken, nextStep } from '../lib/next-step';
import type { TodayMedication, useTodayDoses } from '../hooks/useTodayDoses';
import DoseBadge from './DoseBadge';
import MedicinePanel from './MedicinePanel';
import Button from './ui/Button';
import Card, { Fact } from './ui/Card';
import Disc from './ui/Disc';
import Icon from './ui/Icon';
import Notice from './ui/Notice';

/** The planned time, large, with its part of the day, and what it is now on the right. */
function When({ dose, badge }: { dose: TodayMedication; badge?: ReactNode }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
      <p className="flex flex-wrap items-baseline gap-x-gutter-sm">
        <span className="font-display text-display-lg-mobile tabular-nums text-primary">
          {dose.scheduled_time ? clockTime(dose.scheduled_time) : t('today.noTime')}
        </span>
        {dose.scheduled_time && (
          <span className="font-label text-label-md text-on-surface-variant">{t('home.forPart', { part: t(`today.parts.${dayPart(dose.scheduled_time)}`) })}</span>
        )}
      </p>
      {badge}
    </div>
  );
}

/** The day's answer when there is nothing to do: a drawing, a large sentence, one line. */
function Result({ look, title, children }: { look: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-gutter-md text-center">
      {look}
      <div className="flex flex-col gap-gutter-xs">
        <h2 className="font-headline text-headline-lg text-balance text-on-surface [overflow-wrap:anywhere]">{title}</h2>
        {children}
      </div>
    </div>
  );
}

/** The last medicine taken today, with its real time: here when there is nothing to take now, else under the day's times. */
export function LastTaken({ dose }: { dose: TodayMedication }) {
  const { t } = useTranslation();
  return <Fact icon="check_circle">{t('home.lastTaken', { time: clockTime(dose.taken_at), name: dose.name })}</Fact>;
}

const LINE = 'font-body text-body-lg text-pretty text-on-surface-variant';

/** The first page's one card: the next medicine, whether it was taken, and one button. */
export default function NextMedicine({ today, now, protection }: {
  today: ReturnType<typeof useTodayDoses>; now: number; protection: boolean | null;
}) {
  const { t, i18n } = useTranslation();
  const { medications, loading, failed, refresh, actionError, busyDose, confirmDose } = today;
  const guarded = protection !== false;

  let body: ReactNode;
  if (loading) {
    body = (
      <p role="status" className={`flex min-h-72 flex-col items-center justify-center gap-gutter-md ${LINE}`}>
        <Icon name="progress_activity" className="animate-spin text-headline-lg text-primary" />{t('common.loading')}
      </p>
    );
  } else if (failed) {
    // Never guess from an old answer: somebody could take a medicine twice.
    body = (
      <>
        <div role="alert">
          <Result look={<Icon name="cloud_off" className="text-headline-lg text-error" />} title={t('home.unknown')}>
            <p className={LINE}>{t('home.unknownHelp')}</p>
          </Result>
        </div>
        <Button look="filled" icon="refresh" onClick={() => void refresh()} className="w-full">{t('home.tryAgain')}</Button>
      </>
    );
  } else {
    const step = nextStep(medications, now, guarded);
    const count = (status: string) => medications.filter((dose) => dose.status === status).length;
    const waiting = count('pending_confirmation');
    const missed = medications.filter((dose) => blockOf(dose, medications, now, guarded)?.reason === 'expired').length;
    const last = lastTaken(medications);
    const missedNote = missed > 0 && <Fact icon="warning" look>{t('home.missed', { count: missed })}</Fact>;
    const notes = (last || missed > 0) && (
      <div className="flex flex-col gap-gutter-sm border-t border-outline-variant/40 pt-gutter-md">
        {last && <LastTaken dose={last} />}
        {missedNote}
      </div>
    );

    if (step.kind === 'due') {
      const { dose, block, others } = step;
      const inStock = dose.pills_remaining >= dose.units_per_dose;
      const later = timesLeft(dayPlan(medications, now, guarded)).filter((slot) => slot.doses.every((planned) => planned.dose !== dose)).length;
      body = (
        <>
          <When dose={dose} badge={<DoseBadge state="due">{t('home.notTaken')}</DoseBadge>} />
          <MedicinePanel as="h2" dose={dose} />
          <div className="flex flex-col gap-gutter-sm pt-gutter-xs">
            {block && <Notice icon={DOSE_LOOK.blocked.icon} tone="look">{blockMessage(block, dose, t, i18n.language)}</Notice>}
            {inStock && !block
              ? <Button look="dose" icon="check_circle" to={`/intake?intake=${dose.id}&start=1`}>{t('intake.take')}</Button>
              : <Button look="dose" disabled>{block ? blockLabel(block, t) : t('intake.cannotTake')}</Button>}
            {others > 0 ? <p className="text-center font-body text-body-md text-on-surface-variant">{t('home.others', { count: others })}</p>
              : later > 0 && inStock && !block && <p className="text-center font-body text-body-md text-on-surface-variant">{t('home.laterToday', { count: later })}</p>}
          </div>
          {waiting > 0 && <Button look="link" to="/today" icon="help" end="chevron_right" className="-my-gutter-sm self-center">{t('home.waiting', { count: waiting })}</Button>}
          {missedNote}
        </>
      );
    } else if (step.kind === 'awaiting') {
      const { dose } = step;
      const words = doseWords({ dose, state: 'awaiting', block: null }, t, i18n.language);
      body = (
        <>
          <When dose={dose} badge={<DoseBadge state="awaiting">{words.title}</DoseBadge>} />
          <MedicinePanel as="h2" dose={dose} />
          <p className="whitespace-pre-line font-body text-body-lg text-on-surface">{words.help}</p>
          <div className="flex flex-col gap-gutter-sm">
            <Button look="dose" icon="check_circle" onClick={() => void confirmDose(dose, 'taken')} disabled={busyDose === dose.id}>
              {t('dashboard.confirmTaken')}
            </Button>
            <Button onClick={() => void confirmDose(dose, 'not_taken')} disabled={busyDose === dose.id} className="min-h-[56px] w-full">
              {t('dashboard.confirmNotTaken')}
            </Button>
          </div>
        </>
      );
    } else if (step.kind === 'later') {
      body = (
        <>
          <div className="flex items-center gap-gutter-md">
            <Disc icon="check" tone="fine" />
            <p className="min-w-0 font-headline text-headline-md text-on-surface">{t('home.nothingNow')}</p>
          </div>
          <div className="flex flex-col gap-gutter-sm">
            <p className="font-label text-label-md text-on-surface-variant">{t('home.next')}</p>
            <When dose={step.dose} badge={<DoseBadge state="later">{t('today.notYet')}</DoseBadge>} />
          </div>
          <MedicinePanel as="h2" dose={step.dose} />
          {notes}
        </>
      );
    } else if (step.kind === 'done') {
      const taken = count('taken');
      const all = taken === medications.length;
      body = (
        <>
          <Result look={<Disc icon={all ? 'check_circle_fill' : 'event_available'} tone={all ? 'full' : 'fine'} size="lg" />}
            title={t(all ? 'home.allTaken' : 'home.noMore')}>
            <p className={LINE}>{t('home.progress', { total: medications.length, taken })}</p>
          </Result>
          {notes}
        </>
      );
    } else {
      body = (
        <>
          <Result look={<Disc icon="medication" tone="fine" size="lg" />} title={t('dashboard.noMedications')} />
          <Button look="filled" icon="add_circle" to="/medications" className="w-full">{t('medications.addNew')}</Button>
        </>
      );
    }
  }

  return (
    <Card id="next-medicine" aria-label={t('home.next')} raised>
      {body}
      {actionError && <Notice role="alert" icon="error" tone="error">{actionError}</Notice>}
      {protection === false && (
        <Notice role="status" icon="info" tone="look"
          action={<Button look="link" to="/settings/reminders" end="chevron_right">{t('family.goToSettings')}</Button>}>
          {t('overdose.offNotice')}
        </Notice>
      )}
    </Card>
  );
}
