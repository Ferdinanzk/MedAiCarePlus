import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { dayPart, type PlannedDose } from '../../lib/day-plan';
import { doseLook } from '../../lib/dose-look';
import { doseAmount, doseWords } from '../../lib/dose-words';
import { clockTime, isOpen } from '../../lib/doses';
import type { ScheduleTime } from '../../lib/when-taken';
import DoseBadge from '../DoseBadge';
import MedicinePanel from '../MedicinePanel';
import type { IntakeItem } from '../../hooks/useDoseList';
import Badge from '../ui/Badge';
import Button from '../ui/Button';
import Card, { Fact } from '../ui/Card';
import FoldCard from '../ui/FoldCard';
import { SectionTitle } from '../ui/Heading';
import Row from '../ui/Row';
import { Empty } from '../ui/States';

type Planned = PlannedDose<Omit<IntakeItem, 'schedule_time'> & { taken_at: string | null; schedule_time: ScheduleTime | null }>;

/** Due, but it cannot be recorded: that has to be known before another one is taken. */
const HELD = ['blocked', 'awaiting', 'empty'];

/** The first step of the camera page: which medicine. Those that can be taken now as cards, the one asked for (or due)
 *  first; then those that are held back, with the reason; every other dose of the day behind one button. */
export default function ChooseDose({ doses, asked, opening, asleep, waiting, reachy, onStart, onReachy, onSkip }: {
  doses: Planned[];
  /** The page was opened for this one. */
  asked: (dose: IntakeItem) => boolean;
  /** The camera is being opened: one at a time. */
  opening: boolean;
  /** The list has just come up under the finger (useSettled). */
  asleep: boolean;
  /** Something may have changed this one and the list was not read since: nothing can be done with it. */
  waiting: (dose: IntakeItem) => boolean;
  reachy: boolean;
  onStart: (dose: IntakeItem) => void; onReachy: (dose: IntakeItem) => void; onSkip: (dose: IntakeItem) => void;
}) {
  const { t, i18n } = useTranslation();
  const ready = doses.filter(({ canStart }) => canStart)
    .sort((a, b) => Number(asked(b.dose)) - Number(asked(a.dose)) || Number(b.main) - Number(a.main) || Number(b.state === 'due') - Number(a.state === 'due'));
  const others = doses.filter(({ canStart }) => !canStart);
  const clock = (dose: IntakeItem) => (dose.scheduled_time ? clockTime(dose.scheduled_time) : t('today.noTime'));
  const row = (planned: Planned) => {
    const { dose, state } = planned;
    const part = dose.scheduled_time ? dayPart(dose.scheduled_time) : null;
    const { title, help } = doseWords(planned, t, i18n.language);
    return (
      <li key={dose.id}>
        {/* Skipping a later dose takes no pill, so it stays allowed. */}
        {/* As in the Record: the time it was really taken, else the planned one, which is called planned below. */}
        <Row {...doseLook(state, part)} time={state === 'taken' ? clockTime(dose.taken_at) : clock(dose)} title={dose.name} badge={waiting(dose) ? <Looking small /> : <DoseBadge state={state} part={part} small>{title}</DoseBadge>}
          fold={isOpen(dose) && dose.pills_remaining > 0 && !waiting(dose)
            ? { title: t('today.notThisTime'), children: <Skip dose={dose} onSkip={onSkip} /> } : undefined}>
          {part && <span className="block">{t(`today.parts.${part}`)} · {t('today.planned', { time: clock(dose) })}</span>}
          {[doseAmount(dose, t), t('intakePage.pillsLeft', { n: dose.pills_remaining })].filter(Boolean).join(' · ')}
          {help && <span className="block whitespace-pre-line">{help}</span>}
        </Row>
      </li>
    );
  };
  // With nothing to take now, the next one says from when it can be recorded.
  const next = ready.length === 0 ? others.find(({ state }) => state === 'later') : undefined;
  const held = others.filter((planned) => asked(planned.dose) || HELD.includes(planned.state) || planned === next);
  const rest = others.filter((planned) => !held.includes(planned));

  return (
    <div className="flex flex-col gap-section">
      {ready.length > 0 ? (
        <section aria-labelledby="choose-dose" className="flex flex-col gap-gutter-md">
          <h2 id="choose-dose" className="font-headline text-headline-md text-balance text-on-surface">{t('intakePage.choose')}</h2>
          <div className="grid items-start gap-gutter-md lg:grid-cols-2">
            {ready.map((planned, index) => (
              <Dose key={planned.dose.id} planned={planned} first={index === 0} clock={clock(planned.dose)} badge={(
                <DoseBadge state={planned.state} part={planned.dose.scheduled_time ? dayPart(planned.dose.scheduled_time) : null}>
                  {doseWords(planned, t, i18n.language).title}
                </DoseBadge>
              )} opening={opening} asleep={asleep} waiting={waiting(planned.dose)} reachy={reachy} onStart={onStart} onReachy={onReachy} onSkip={onSkip} />
            ))}
          </div>
        </section>
      ) : (
        <Empty icon="event_available" title={t('intakePage.nothingNow')}
          action={<Button look="filled" icon="today_fill" to="/today">{t('intakePage.seeToday')}</Button>} />
      )}
      {held.length > 0 && (
        <section aria-labelledby="held-doses" className="flex flex-col gap-gutter-sm">
          <SectionTitle id="held-doses">{t('intakePage.held')}</SectionTitle>
          <ul className="flex flex-col gap-gutter-sm">{held.map(row)}</ul>
        </section>
      )}
      {rest.length > 0 && (
        <FoldCard icon="medication" title={t('intakePage.others', { n: rest.length })}>
          <ul className="flex flex-col gap-gutter-sm">{rest.map(row)}</ul>
        </FoldCard>
      )}
    </div>
  );
}

/** In the place of the state, until the list was read again: neither open nor taken is said meanwhile. */
function Looking({ small }: { small?: boolean }) {
  const { t } = useTranslation();
  return <Badge tone="quiet" icon="history" small={small}>{t('intakePage.looking')}</Badge>;
}

function Skip({ dose, onSkip }: { dose: IntakeItem; onSkip: (dose: IntakeItem) => void }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col gap-gutter-sm">
      <p className="font-body text-body-md text-on-surface">{t('today.skipHelp')}</p>
      <Button onClick={() => onSkip(dose)} className="min-h-[56px] w-full">{t('today.skipOne', { name: dose.name })}</Button>
    </div>
  );
}

/** A dose that can be taken now. The first one is the large one with the filled button; the others keep their rarer
 *  choices behind one. */
function Dose({ planned: { dose }, first, clock, badge, opening, asleep, waiting, reachy, onStart, onReachy, onSkip }: {
  planned: Planned; first: boolean; clock: string; badge: ReactNode; opening: boolean; asleep: boolean; waiting: boolean; reachy: boolean;
  onStart: (dose: IntakeItem) => void; onReachy: (dose: IntakeItem) => void; onSkip: (dose: IntakeItem) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const id = `choose-${dose.id}`;
  const left = t('intakePage.pillsLeft', { n: dose.pills_remaining });
  const withReachy = reachy && (
    <Button icon="smart_toy" disabled={opening} asleep={asleep} onClick={() => onReachy(dose)} aria-describedby={id} className="w-full">{t('reachy.useReachy')}</Button>
  );
  return (
    // On Kebbi's low screen the first one is as wide as the page: the medicine left, what can be done with it right
    <Card as="article" aria-labelledby={id} edge={first ? 'now' : 'none'} raised={first}
      className={first ? `low:col-span-2 ${waiting ? '' : 'low:grid low:grid-cols-2 low:items-start low:gap-gutter-lg'}` : 'gap-gutter-sm'}>
      <div className={`flex min-w-0 flex-col ${first ? 'gap-gutter-md' : 'gap-gutter-sm'}`}>
        <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
          <p className={`font-display tabular-nums ${first ? 'text-display-lg-mobile text-primary' : 'text-headline-md text-on-surface'}`}>{clock}</p>
          {waiting ? <Looking /> : badge}
        </div>
        {first ? <><MedicinePanel as="h3" id={id} dose={dose} /><Fact icon="inventory_2">{left}</Fact></> : (
          <div className="flex flex-col gap-gutter-xs">
            <h3 id={id} className="font-title text-title-lg text-on-surface [overflow-wrap:anywhere]">{dose.name}</h3>
            <p className="font-body text-body-md text-on-surface-variant">{[doseAmount(dose, t), left].filter(Boolean).join(' · ')}</p>
          </div>
        )}
      </div>
      {!waiting && <div className="flex flex-col gap-gutter-sm">
        <Button look={first ? 'dose' : 'outlined'} icon="videocam_fill" disabled={opening} asleep={asleep} onClick={() => onStart(dose)} aria-describedby={id}
          className={first ? '' : 'min-h-[56px] w-full'}>{t('intakePage.startCamera')}</Button>
        {first && withReachy}
        <Button look="link" end={open ? 'expand_less' : 'expand_more'} aria-expanded={open} onClick={() => setOpen(!open)}
          className="-mb-gutter-md self-center">{t(!first && reachy ? 'intakePage.more' : 'today.notThisTime')}</Button>
        {open && (
          <div className="mt-gutter-sm flex flex-col gap-gutter-md rounded-lg bg-surface-container-low p-gutter-md">
            {!first && withReachy}
            <Skip dose={dose} onSkip={onSkip} />
          </div>
        )}
      </div>}
    </Card>
  );
}
