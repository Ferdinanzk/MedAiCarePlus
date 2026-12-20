import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { cardProblem, MEAL_SLOTS, na, withDays, timesPerDayOf, withAsNeeded, withSlot } from '../../lib/scan';
import type { ActiveMedicine, MedicineDraft } from '../../lib/scan';
import { isTyped } from '../../lib/scan-cards';
import type { Question } from '../../lib/scan-questions';
import { dayText, join, tabletText } from '../../lib/scan-words';
import { verb } from '../../lib/when-words';
import { useSettled } from '../../hooks/useSettled';
import Button from '../ui/Button';
import Card from '../ui/Card';
import { TextField } from '../ui/Field';
import Icon from '../ui/Icon';
import Notice from '../ui/Notice';
import { SlotTicks, type ChangeMedicine, type Field } from './MedicineFields';

const HELP = 'font-body text-body-md text-pretty text-on-surface-variant';

/**
 * One question about what the photo did not say, with big answers. `change` keeps the question on screen while the
 * patient fills it in; `done` ends it.
 */
export default function MedicineQuestion({ question, draft, today, start, medicines, change, done, edit }: {
  question: Question; draft: MedicineDraft; today: string; start: string; medicines: ActiveMedicine[];
  change: ChangeMedicine; done: () => void; edit: (field: Field) => void;
}) {
  const { t, i18n } = useTranslation();
  const settled = useSettled(question);
  const [refused, setRefused] = useState(false);
  const day = (iso: string) => dayText(t, iso, i18n.language);
  const tablets = draft.doseForm === 'solid_oral';
  const problem = cardProblem(draft, today);

  const button = (label: ReactNode, press: () => void, main = false) => (
    <Button look={main ? 'filled' : 'outlined'} asleep={!settled} onClick={press} className="min-h-[56px] w-full">{label}</Button>
  );
  /** One of several answers: it changes the medicine and is the whole answer. */
  const answer = (label: ReactNode, set: (d: MedicineDraft) => MedicineDraft) => button(label, () => { change(set); done(); });
  /** For an answer that is typed: the problem is said here, and the question stays until it can be used. */
  const typed = (bad: boolean) => button(t('scan.answers.done'), () => (bad ? setRefused(true) : done()), true);
  const type: ChangeMedicine = (set) => { setRefused(false); change(set); };

  let hint = isTyped(draft) ? t('scan.ask.typedHint') : t('scan.ask.hint');
  let title: string;
  let body: ReactNode;

  if (question === 'name') {
    title = t('scan.ask.name');
    body = (
      <>
        <TextField label={t('medications.name')} value={draft.name} onChange={({ target: { value } }) => type((d) => ({ ...d, name: value }))} />
        {typed(problem === 'name')}
      </>
    );
  } else if (question === 'which') {
    title = t('scan.renewWhich');
    hint = t('scan.renewPickFirst');
    body = medicines.filter((med) => draft.matchIds?.includes(med.id)).map((med) => (
      <div key={med.id}>
        {button(
          <>
            <span className="block">{[med.name, na(med.dosage ?? '')].filter(Boolean).join(' ')}</span>
            <span className="block font-body text-body-md text-on-surface-variant">
              {join(t, [t(tablets ? 'scan.leftPills' : 'scan.leftUses', { count: med.pills_remaining }),
                med.use_before && t('scan.until', { date: day(med.use_before) })])}
            </span>
          </>, () => { change((d) => ({ ...d, targetId: med.id })); done(); })}
      </div>
    ));
  } else if (question === 'times') {
    title = t('when.title', verb(draft.doseForm));
    const days = Math.round((draft.source.interval_hours ?? 0) / 24);
    body = (
      <>
        <p className={HELP}>{t('scan.ask.timesHint')}</p>
        {days > 1 && <p className={HELP}>{t('scan.everyFewDays', { days })}</p>}
        <SlotTicks draft={draft} change={type} />
        {/* Without a time nobody is reminded, so that is an answer of its own (when-taken.lacksTime). */}
        {timesPerDayOf(draft) > 0 ? typed(problem === 'tooManyTimes')
          : answer(t('when.asNeeded', verb(draft.doseForm)), (d) => withAsNeeded(d, true))}
      </>
    );
  } else if (question === 'amount') {
    title = t('scan.ask.amount');
    const printed = na(draft.source.amount_each_intake);
    if (printed) hint = t('scan.ask.amountHint', { text: printed });
    body = (
      <>
        {['0.5', '1', '2'].map((units) => <div key={units}>{answer(tabletText(t, Number(units)), (d) => ({ ...d, unitsPerDose: units }))}</div>)}
        {button(t('scan.answers.other'), () => edit('amount'))}
      </>
    );
  } else if (question === 'most') {
    title = t('scan.ask.most');
    body = (
      <>
        <div className="grid grid-cols-2 gap-gutter-sm">
          {[1, 2, 3, 4].map((count) => (
            <div key={count}>{answer(t('scan.uses', { count }), (d) => ({ ...d, maxDaily: String(count) }))}</div>
          ))}
        </div>
        {button(t('scan.answers.other'), () => edit('times'))}
        {button(t('scan.notPrinted'), () => { change((d) => ({ ...d, maxDaily: '' })); done(); })}
      </>
    );
  } else if (question === 'meals') {
    title = t('when.mealTitle');
    body = (
      <>
        {MEAL_SLOTS.map((slot) => (
          <div key={slot}>{answer(t(`when.meals.${slot}`), (d) => withSlot(d, slot, true))}</div>
        ))}
        {button(t('when.meals.unknown'), done)}
      </>
    );
  } else if (question === 'days') {
    title = t('scan.ask.days');
    const kept = draft.renewal?.oldLastDay;
    if (kept) hint = t('scan.ask.daysKept', { date: day(kept) });
    body = (
      <>
        <TextField label={t('scan.days')} value={draft.days} type="number" inputMode="numeric" min={1} max={365}
          onChange={({ target: { value } }) => type((d) => withDays(d, value, start))} />
        {draft.days.trim() !== '' ? typed(problem === 'days')
          : button(kept ? t('scan.notPrinted') : draft.lastDay ? t('scan.answers.untilUseBefore', { date: day(draft.lastDay) }) : t('scan.noEnd'),
            () => done())}
      </>
    );
  } else if (question === 'start') {
    title = t('scan.ask.start');
    hint = t('scan.ask.startHint', { date: day(draft.lastDay) });
    body = (
      <>
        {button(t('scan.answers.startToday'), done)}
        {button(t('scan.answers.startOther'), () => edit('days'))}
      </>
    );
  } else {
    title = t(tablets ? 'scan.ask.stock' : 'scan.ask.stockUses');
    body = (
      <>
        <TextField type="number" inputMode="decimal" min={0} step="0.5" value={draft.stock}
          label={t(tablets ? 'scan.renewBagPills' : 'scan.renewBagDoses')} onChange={({ target: { value } }) => type((d) => ({ ...d, stock: value }))} />
        {typed(problem === 'stock' || problem === 'stockLow')}
      </>
    );
  }

  return (
    <Card as="div" edge="now" role="group" aria-labelledby="scan-question">
      <div className="flex items-start gap-gutter-sm">
        <Icon name="help" className="mt-[0.1875rem] text-headline-md text-secondary" />
        <div className="min-w-0 flex-1">
          <h3 id="scan-question" className="font-headline text-headline-md text-on-surface">{title}</h3>
          <p className={HELP}>{hint}</p>
        </div>
      </div>
      {body}
      {refused && problem && <Notice role="alert" icon="error" tone="error">{t(`scan.problems.${problem}`)}</Notice>}
    </Card>
  );
}
