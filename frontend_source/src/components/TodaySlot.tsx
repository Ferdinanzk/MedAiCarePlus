import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TodayMedication } from '../hooks/useTodayDoses';
import { dayPart, type PlannedDose, type TimeSlot } from '../lib/day-plan';
import { doseGroups } from '../lib/dose-groups';
import { doseAmount, doseWords, groupNames, takenWords } from '../lib/dose-words';
import { clockTime } from '../lib/doses';
import { mealLine } from '../lib/when-words';
import DoseBadge from './DoseBadge';
import DoseRow, { KeptExpression } from './DoseRow';
import MedicinePanel from './MedicinePanel';
import TakenDoseDetails from './TakenDoseDetails';
import Button from './ui/Button';
import Card, { Fact, Panel } from './ui/Card';
import { Fold } from './ui/FoldCard';

type Slot = TimeSlot<TodayMedication>;
type Planned = PlannedDose<TodayMedication>;

const isOver = ({ state }: Planned) => state === 'taken' || state === 'skipped' || state === 'missed';
const NAME = 'font-title text-title-lg text-on-surface [overflow-wrap:anywhere]';
const HELP = 'whitespace-pre-line font-body text-body-lg text-pretty text-on-surface [overflow-wrap:anywhere]';

/** A time of the day with something still open: its time, its state, its medicines, and what can be done now. The state is
 *  said once when every medicine shares it. */
export function OpenSlot({ slot, busyDose, onStart, onSkip, onConfirm }: {
  slot: Slot;
  busyDose: number | null;
  onStart: (dose: TodayMedication) => void;
  onSkip: (dose: TodayMedication) => void;
  onConfirm: (dose: TodayMedication, answer: 'taken' | 'not_taken') => void;
}) {
  const { t, i18n } = useTranslation();
  const now = slot.kind === 'now';
  const later = slot.kind === 'later';
  const [answering, setAnswering] = useState(false);
  const [skipping, setSkipping] = useState(false);
  // Beside a medicine to take now, an earlier one that waits for an answer keeps its buttons behind one.
  const folded = !now && !answering;
  const words = (planned: Planned) => (planned.state === 'awaiting' && folded
    ? { title: t('intake.pendingConfirmation'), help: t('today.doNotRepeat') } : doseWords(planned, t, i18n.language));
  const first = slot.doses[0];
  const part = slot.at ? dayPart(slot.at) : null;
  // A blocked dose's reason names its medicine, so it stays with it.
  const shared = first.state !== 'blocked' && slot.doses.every((planned) => isOver(planned) || (planned.state === first.state
    && words(planned).title === words(first).title && words(planned).help === words(first).help)) ? words(first) : null;
  const single = slot.doses.length === 1;
  const skippable = slot.doses.filter(({ canSkip }) => canSkip);
  const toAnswer = folded && slot.doses.some(({ state }) => state === 'awaiting');
  const id = `slot-${first.dose.id}`;

  const actions = ({ dose, state, canStart, main }: Planned, nameId: string) => {
    if (canStart) {
      return (
        <Button look={main ? 'dose' : 'outlined'} icon={main ? 'check_circle' : undefined} onClick={() => onStart(dose)} aria-describedby={nameId}
          className={main ? '' : 'min-h-[56px] w-full'}>{t('intake.take')}</Button>
      );
    }
    if (state !== 'awaiting' || folded) return null;
    return (
      <div className="flex flex-col gap-gutter-sm">
        <Button look={main ? 'dose' : 'outlined'} icon={main ? 'check_circle' : undefined} onClick={() => onConfirm(dose, 'taken')}
          disabled={busyDose === dose.id} aria-describedby={nameId} className={main ? '' : 'min-h-[56px] w-full'}>{t('dashboard.confirmTaken')}</Button>
        <Button onClick={() => onConfirm(dose, 'not_taken')} disabled={busyDose === dose.id} aria-describedby={nameId}
          className="min-h-[56px] w-full">{t('dashboard.confirmNotTaken')}</Button>
      </div>
    );
  };

  return (
    <Card as="article" aria-labelledby={id} edge={now ? 'now' : 'none'} raised={now} className={later ? 'gap-gutter-sm' : ''}>
      <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
        <h3 id={id} className="flex flex-wrap items-baseline gap-x-gutter-sm">
          {/* Beside the time a medicine was taken, this one is named. */}
          {slot.doses.some(({ state }) => state === 'taken') && <span className="font-label text-label-md text-on-surface-variant">{t('today.plannedTime')}</span>}{' '}
          <span className={`font-display tabular-nums ${now ? 'text-display-lg-mobile text-primary' : 'text-headline-md text-on-surface'}`}>
            {slot.at ? clockTime(slot.at) : t('today.noTime')}
          </span>{' '}
          {!single && <span className="font-label text-label-md text-on-surface-variant">{t('today.count', { count: slot.doses.length })}</span>}
        </h3>
        {shared && <DoseBadge state={first.state} part={part}>{shared.title}</DoseBadge>}
      </div>
      {shared?.help && !single && !later && <p className={HELP}>{shared.help}</p>}

      <ul className="flex flex-col gap-gutter-md">
        {slot.doses.map((planned) => {
          const { dose, state, main } = planned;
          const { title, help } = words(planned);
          if (isOver(planned)) {
            return (
              <li key={dose.id} className="flex flex-col gap-gutter-sm">
                <DoseRow id={dose.id} name={dose.name} amount={doseAmount(dose, t)} state={state} title={title} help={help} />
                <KeptExpression doses={[dose]} />
              </li>
            );
          }
          const nameId = `dose-name-${dose.id}`;
          const amount = [doseAmount(dose, t), mealLine(t, dose.schedule_time, dose.dose_form ?? 'solid_oral')].filter(Boolean).join(' · ');
          return (
            <li key={dose.id} className={`flex flex-col ${now ? 'gap-gutter-md' : 'gap-gutter-sm'}`}>
              {now ? <MedicinePanel dose={dose} id={nameId} small={!main} /> : (
                <div className="flex flex-col gap-gutter-xs">
                  <p id={nameId} className={NAME}>{dose.name}</p>
                  <p className="font-body text-body-md text-on-surface-variant">{amount}</p>
                </div>
              )}
              <KeptExpression doses={[dose]} />
              {!shared && <div><DoseBadge state={state} part={part}>{title}</DoseBadge></div>}
              {help && (!shared || (single && !later)) && <p className={HELP}>{help}</p>}
              {actions(planned, nameId)}
              {state === 'awaiting' && !folded && <Fold title={t('today.whyAsked')} place="-my-gutter-sm"><TakenDoseDetails intakeId={dose.id} /></Fold>}
            </li>
          );
        })}
      </ul>
      {later && shared?.help && <Fact icon="schedule">{shared.help}</Fact>}

      {toAnswer && <Button onClick={() => setAnswering(true)} className="min-h-[56px] w-full">{t('today.answer')}</Button>}

      {skippable.length > 0 && (
        <div className="-mt-gutter-sm flex flex-col gap-gutter-sm">
          <Button end={skipping ? 'expand_less' : 'expand_more'} onClick={() => setSkipping(!skipping)} aria-expanded={skipping}
            aria-controls={`${id}-skip`} className="w-full">{t('today.notThisTime')}</Button>
          {skipping && (
            <div id={`${id}-skip`} className="flex flex-col gap-gutter-sm rounded-lg bg-surface-container-low p-gutter-md">
              <p className="font-body text-body-md text-on-surface">{t('today.skipHelp')}</p>
              {skippable.map(({ dose }) => (
                <Button key={dose.id} onClick={() => onSkip(dose)} disabled={busyDose === dose.id} className="min-h-[56px] w-full">
                  {t('today.skipOne', { name: dose.name })}
                </Button>
              ))}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

/** Times of one part of the day that are over: what was taken and what was not in a few lines, the rest when opened. */
export function ClosedSlots({ slots }: { slots: Slot[] }) {
  const { t, i18n } = useTranslation();
  const doses = slots.flatMap((slot) => slot.doses);
  const clock = (slot: Slot) => (slot.at ? clockTime(slot.at) : t('today.noTime'));
  const times = slots.length > 2 ? t('today.timeRange', { first: clock(slots[0]), last: clock(slots[slots.length - 1]) })
    : slots.map(clock).join(t('today.comma'));
  const states = new Map(doses.map(({ dose, state }) => [dose, state]));
  const groups = doseGroups(doses.map(({ dose }) => dose), (dose) => states.get(dose)!).map(({ state, doses: same }) => ({
    state, id: same[0].id, names: groupNames(state, same, t),
    title: state === 'missed' ? t('overdose.label.expired') : state === 'skipped' ? t('today.skipped') : takenWords(same, t),
  }));
  const single = doses.length === 1 ? doses[0].dose : null;
  const badge = ({ state, title }: typeof groups[number]) => <DoseBadge state={state}>{title}</DoseBadge>;

  return (
    <Card as="article" soft aria-label={times} className="gap-gutter-sm">
      {/* With this little room between them, "planned 08:00" and "taken at 08:06" stand side by side on a phone. */}
      <div className="flex flex-wrap items-center justify-between gap-x-gutter-xs gap-y-gutter-sm">
        <p className="flex flex-wrap items-baseline gap-x-gutter-xs text-on-surface-variant">
          <span className="font-label text-label-md">{t('today.plannedTime')}</span>{' '}
          <span className="font-display text-headline-md tabular-nums">{times}</span>
        </p>
        {groups.length === 1 && badge(groups[0])}
      </div>
      {groups.length > 1 ? groups.map((group) => (
        <Panel key={group.id} white>
          <div>{badge(group)}</div>
          <p className={NAME}>{group.names}</p>
        </Panel>
      )) : (
        <div className="flex flex-col gap-gutter-xs">
          <p className={NAME}>{groups[0].names}</p>
          {single && <p className="font-body text-body-md text-on-surface-variant">{doseAmount(single, t)}</p>}
        </div>
      )}
      <KeptExpression doses={doses.map(({ dose }) => dose)} named={!single} />
      {(!single || single.status === 'taken') && (
        <Fold title={t('doseDetails.show')} place="-mb-gutter-md -mt-gutter-sm">
          {single ? <TakenDoseDetails intakeId={single.id} /> : (
            <ul className="flex flex-col gap-gutter-md">
              {slots.flatMap((slot) => slot.doses.map((planned) => (
                <li key={planned.dose.id} className="flex flex-col gap-gutter-xs border-t border-outline-variant/60 pt-gutter-md">
                  {slots.length > 1 && <p className="font-label text-label-md tabular-nums text-on-surface-variant">{t('today.planned', { time: clock(slot) })}</p>}
                  <DoseRow id={planned.dose.id} name={planned.dose.name} amount={doseAmount(planned.dose, t)} state={planned.state}
                    {...doseWords(planned, t, i18n.language)} />
                </li>
              )))}
            </ul>
          )}
        </Fold>
      )}
    </Card>
  );
}
