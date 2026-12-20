import { useTranslation } from 'react-i18next';
import { DOSE_FORMS, MAX_TIMES, TIME_SLOTS, timesPerDayOf, withAsNeeded, withDays, withSlot, withTimesPerDay, withoutCustomTime } from '../../lib/scan';
import type { DoseForm, MedicineDraft } from '../../lib/scan';
import { isRenewal } from '../../lib/scan-cards';
import type { Question } from '../../lib/scan-questions';
import { PRESET_TIMES } from '../../lib/when-taken';
import { timeWords, verb } from '../../lib/when-words';
import MealChoice from '../MealChoice';
import TimeChips from '../TimeChips';
import Button from '../ui/Button';
import { Field as Labelled, TextField } from '../ui/Field';
import { INPUT } from '../ui/input';
import Notice from '../ui/Notice';
import Tick from '../ui/Tick';

export type Field = 'name' | 'amount' | 'times' | 'meals' | 'days' | 'stock';

/** Changes the medicine. `answers`: the questions this change settles. */
export type ChangeMedicine = (change: (draft: MedicineDraft) => MedicineDraft, ...answers: Question[]) => void;

/** The parts of the day a medicine is taken in, each with the clock time it is saved with. */
export function SlotTicks({ draft, change, answers }: { draft: MedicineDraft; change: ChangeMedicine; answers?: Question }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap gap-gutter-sm sm:grid sm:grid-cols-2">
      {TIME_SLOTS.map((slot) => (
        <Tick key={slot} checked={draft.slots[slot]} onChange={(on) => change((d) => withSlot(d, slot, on), ...(answers ? [answers] : []))}>
          <span className="tabular-nums">{timeWords(t, PRESET_TIMES[slot])}</span>
        </Tick>
      ))}
    </div>
  );
}

/** Everything that can be corrected on one line of the medicine, as boxes and fields. */
export default function MedicineFields({ field, draft, start, change }: {
  field: Field; draft: MedicineDraft; start: string; change: ChangeMedicine;
}) {
  const { t } = useTranslation();
  const tablets = draft.doseForm === 'solid_oral';
  const renewal = isRenewal(draft);

  if (field === 'name') {
    return (
      <>
        <TextField label={t('medications.name')} value={draft.name}
          onChange={({ target: { value } }) => change((d) => ({ ...d, name: value }))} />
        <TextField label={t('scan.strength')} value={draft.dosage}
          onChange={({ target: { value } }) => change((d) => ({ ...d, dosage: value }))} />
      </>
    );
  }
  if (field === 'amount') {
    return (
      <>
        <TextField label={t('medications.unitsPerDose')} value={draft.unitsPerDose} type="number" inputMode="decimal" min={0.25} step="0.25"
          onChange={({ target: { value } }) => change((d) => ({ ...d, unitsPerDose: value }), 'amount')} />
        <Labelled label={t('medications.doseForm')}>
          {(control) => (
            <select {...control} className={INPUT} value={draft.doseForm}
              onChange={(event) => { const doseForm = event.target.value as DoseForm; change((d) => ({ ...d, doseForm })); }}>
              {DOSE_FORMS.map((form) => <option key={form} value={form}>{t(`medications.doseForms.${form}`)}</option>)}
            </select>
          )}
        </Labelled>
      </>
    );
  }
  if (field === 'times') {
    return (
      <>
        <SlotTicks draft={draft} change={change} answers="times" />
        {draft.customTimes.length > 0 && (
          <div className="flex flex-col gap-gutter-xs">
            <p className="font-label text-label-md text-on-surface">{t('medications.customTimes')}</p>
            <TimeChips times={draft.customTimes} onRemove={(time) => change((d) => withoutCustomTime(d, time), 'times')} />
          </div>
        )}
        <div className="flex"><Tick checked={draft.asNeeded} onChange={(on) => change((d) => withAsNeeded(d, on), 'times')}>{t('when.asNeeded', verb(draft.doseForm))}</Tick></div>
        {draft.asNeeded
          // As needed: the daily maximum for overdose protection; it never sets dose times or reminders.
          ? <TextField label={t('scan.maxDaily')} value={draft.maxDaily} type="number" inputMode="numeric" min={1} max={24}
            onChange={({ target: { value } }) => change((d) => ({ ...d, maxDaily: value }), 'most')} />
          : <TextField label={t('scan.timesPerDay')} value={draft.timesPerDay} type="number" inputMode="numeric" min={1} max={8}
            onChange={({ target: { value } }) => change((d) => withTimesPerDay(d, value), 'times')} />}
        {/* A number the boxes above cannot follow changes nothing: the boxes are what is stored. */}
        {!draft.asNeeded && draft.timesPerDay.trim() !== '' && Number(draft.timesPerDay) !== timesPerDayOf(draft) && (
          <Notice icon="error" tone="error">{t('scan.timesRange', { max: MAX_TIMES })}</Notice>
        )}
      </>
    );
  }
  if (field === 'meals') {
    return <MealChoice marks={draft.slots} onChange={(marks) => change((d) => ({ ...d, slots: { ...d.slots, ...marks } }), 'meals')} />;
  }
  if (field === 'days') {
    return (
      <>
        <TextField label={t('scan.days')} value={draft.days} type="number" inputMode="numeric" min={1} max={365}
          onChange={({ target: { value } }) => change((d) => withDays(d, value, start), 'days')} />
        {/* A renewal's new last day comes from the days (shown with its other figures, old and new). */}
        {!renewal && (
          <>
            <TextField label={t('scan.lastDay')} value={draft.lastDay} type="date"
              onChange={({ target: { value } }) => change((d) => ({ ...d, lastDay: value }), 'start', 'days')} />
            {(draft.lastDay !== '' || draft.days !== '') && (
              <Button onClick={() => change((d) => ({ ...d, days: '', lastDay: '' }), 'days')} className="w-full">{t('scan.noEndShort')}</Button>
            )}
          </>
        )}
      </>
    );
  }
  return (
    // On a renewal card the field holds this bag's pills, which are added to those on hand.
    <TextField type="number" inputMode="decimal" min={0} step="0.5" value={draft.stock}
      label={renewal ? t(tablets ? 'scan.renewBagPills' : 'scan.renewBagDoses') : t(tablets ? 'scan.stock' : 'scan.stockDoses')}
      onChange={({ target: { value } }) => change((d) => ({ ...d, stock: value }), 'stock')} />
  );
}
