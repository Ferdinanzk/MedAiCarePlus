import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useStillHere } from '../hooks/useStillHere';
import { getExpiryStatus, lastReminderDay } from '../lib/expiry';
import { forgetRefusals } from '../lib/doses';
import { hours, type Medication } from '../lib/medicines';
import { newId } from '../lib/request-id';
import { DOSE_FORMS, type DoseForm } from '../lib/scan';
import { saveOf, send, setAside, unanswered, whyWaiting, type Save } from '../lib/unanswered';
import { clockTimes, EMPTY_SCHEDULE, isAsNeeded, isPractice, lacksTime, metaToSend, normalizeScheduleTime, scheduleToSend } from '../lib/when-taken';
import { planWords } from '../lib/when-words';
import { WhenAsk, WhenPlan } from './WhenPlan';
import WhenTaken from './WhenTaken';
import Button from './ui/Button';
import { FormWindow } from './ui/Dialog';
import { Field, TextField } from './ui/Field';
import FormEnd from './ui/FormEnd';
import Notice from './ui/Notice';
import SwitchRow from './ui/SwitchRow';
import { INPUT } from './ui/input';

const MAX_TIMES = 12;   // the server's MAX_TIMES_PER_DAY (tests/test_schedule_adherence.py compares them)

/**
 * The server's minimum gap when none is set (overdose protection): half the shortest gap between the day's dose
 * times, counting the one past midnight (once a day: 12 h), or 4 h for a medicine without times.
 */
function defaultGapMinutes(times: string[]): number {
  if (times.length === 0) return 240;
  const minutes = times.map((time) => Number(time.slice(0, 2)) * 60 + Number(time.slice(3, 5))).sort((a, b) => a - b);
  return Math.min(...minutes.map((value, i) => (i + 1 < minutes.length ? minutes[i + 1] : minutes[0] + 1440) - value)) / 2;
}

/** Blank = null, the default; otherwise minutes within the column's 30..2880. */
function gapMinutes(text: string): number | null {
  const value = Number(text);
  if (text.trim() === '' || !Number.isFinite(value) || value <= 0) return null;
  return Math.min(2880, Math.max(30, Math.round(value * 60)));
}

/** Blank = null, the default; otherwise 1..24. */
function dailyMax(text: string): number | null {
  const value = Number(text);
  if (text.trim() === '' || !Number.isFinite(value) || value < 1) return null;
  return Math.min(24, Math.round(value));
}

/** The form's answers: a new medicine's, or the stored one's. */
const answersOf = (med: Medication | null) => ({
  name: med?.name ?? '',
  dosage: med?.dosage || '',
  total_pills: med?.total_pills ?? 30,
  pills_remaining: Number(med?.pills_remaining ?? 30),
  instructions: med?.instructions || '',
  warning: med?.warning || '',
  pill_description: med?.pill_description || '',
  use_before: med?.use_before || '',
  is_active: med?.is_active ?? true,
  schedule_time: normalizeScheduleTime(med?.schedule_time) || { ...EMPTY_SCHEDULE },
  as_needed: isAsNeeded(med?.prescription_meta),
  dose_form: med?.dose_form || 'solid_oral' as DoseForm,
  units_per_dose: Number(med?.units_per_dose ?? 1),
  // Text, so blank means "use the default".
  min_gap_hours: med?.min_interval_minutes ? hours(med.min_interval_minutes) : '',
  max_daily: med?.max_daily_doses ? String(med.max_daily_doses) : '',
});
type Answers = ReturnType<typeof answersOf>;
const NEW = 'new medicine';

/** A part of the form, with its name where it has one. Two short fields stand side by side where there is room. */
const Part = ({ title, children }: { title?: string; children: ReactNode }) => (
  <div className="flex flex-col gap-gutter-md px-gutter-lg py-gutter-lg">
    {title && <h3 className="font-title text-title-lg text-on-surface">{title}</h3>}
    {children}
  </div>
);
const Pair = ({ children }: { children: ReactNode }) => (
  <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,11rem),1fr))] items-end gap-gutter-md">{children}</div>
);

/**
 * Add a medicine, or change one (`medicine`); with `atTimes` it opens straight at when the medicine is taken. From the
 * moment it is sent its values are locked until the server has spoken about it, a new medicine's also when the form is
 * closed and opened again: they may be stored already.
 */
export default function MedicineForm({ medicine, atTimes = false, onClose, onSetAside }: {
  medicine: Medication | null; atTimes?: boolean;
  /** `changed`: something was stored, or may have been. */
  onClose: (changed: boolean) => void;
  /** The person does not wait any longer for the answer about a new medicine. */
  onSetAside: (name: string) => void;
}) {
  const { t } = useTranslation();
  // What it saves to is fixed here, with the fields: nothing that happens outside can give typed values another medicine.
  const [stored] = useState(medicine);
  const [requestId] = useState(newId);
  // On its way, or without an answer. A change of a stored medicine is not kept: the list says what is stored of it.
  const [sent, setSent] = useState<Save<Answers> | undefined>(() => (stored ? undefined : unanswered(NEW)));
  const [sending, setSending] = useState(false);
  const [form, setForm] = useState(() => sent?.values ?? answersOf(stored));
  const endRef = useRef<HTMLDivElement>(null);
  // Its fields and buttons sleep now: the keyboard waits beside them, not on the page under the window.
  useEffect(() => { if (sent) endRef.current?.focus({ preventScroll: true }); }, [sent, sending]);
  const waiting = (status: number | null) => t(whyWaiting(status), { button: t('common.save') });
  const [formError, setFormError] = useState(() => (sent ? waiting(sent.status) : ''));
  const stillHere = useStillHere('form');
  // Save was pressed for a medicine without a time: somebody has to say that it is taken only when needed.
  const [asking, setAsking] = useState(false);
  const timesRef = useRef<HTMLDivElement>(null);

  /** To "when do you take it?" in the form, which may be far below what is on screen. */
  const goToTimes = () => {
    timesRef.current?.scrollIntoView({ block: 'start' });
    timesRef.current?.focus({ preventScroll: true });
  };
  useEffect(() => { if (atTimes) goToTimes(); }, [atTimes]);

  const set = (change: Partial<typeof form>) => setForm((current) => ({ ...current, ...change }));
  const formTimes = clockTimes(form.schedule_time);
  const practice = isPractice(stored?.prescription_meta);
  const noTime = lacksTime({ times: formTimes.length, asNeeded: form.as_needed, practice });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (sending) return;
    setFormError('');
    if (sent) {
      deliver(sent);
      return;
    }
    if (formTimes.length > MAX_TIMES) {
      setFormError(t('medications.tooManyTimes', { count: formTimes.length, max: MAX_TIMES }));
      return;
    }
    if (noTime) setAsking(true);
    else save(form.as_needed);
  };

  const save = (asNeeded: boolean) => {
    const body = {
      name: form.name,
      dosage: form.dosage || null,
      total_pills: form.total_pills,
      pills_remaining: Math.round(form.pills_remaining * 100) / 100,
      instructions: form.instructions || null,
      warning: form.warning || null,
      pill_description: form.pill_description || null,
      use_before: form.use_before || null,
      is_active: form.is_active,
      dose_form: form.dose_form,
      units_per_dose: form.units_per_dose,
      schedule_time: scheduleToSend(form.schedule_time),
      // Always sent, so clearing a field on edit returns that limit to the default.
      min_interval_minutes: gapMinutes(form.min_gap_hours),
      max_daily_doses: dailyMax(form.max_daily),
      // The update stores what it is sent: an edit keeps what the scan read (pharmacy, dates, course end).
      prescription_meta: metaToSend(stored?.prescription_meta, asNeeded),
    };
    deliver(saveOf({
      about: stored ? null : NEW, url: stored ? `/api/medications/${stored.id}` : '/api/medications', body,
      values: { ...form, as_needed: asNeeded }, id: requestId,
    }));
  };

  const deliver = async (save: Save<Answers>) => {
    setSent(save);
    setSending(true);
    const here = stillHere();
    const answer = await send(save);
    // New limits or times change what the server refuses.
    if (answer.state !== 'refused') forgetRefusals();
    // The person left the page with the phone's back button: the answer must not move the page they are on now.
    if (!here()) return;
    if (answer.state === 'stored') {
      onClose(true);
      return;
    }
    setSending(false);
    if (answer.state === 'unanswered') {
      setFormError(waiting(answer.status));
      return;
    }
    setSent(undefined);
    setFormError(t(answer.status === 401 ? 'scan.notLoggedIn' : 'medications.saveFailed'));
  };

  const formGap = hours(defaultGapMinutes(formTimes));
  // Limits that contradict the medicine's own schedule refuse some of its scheduled doses every day. A pharmacist
  // may mean that, so it is a warning, not a block.
  const setGap = gapMinutes(form.min_gap_hours);
  const setMax = dailyMax(form.max_daily);
  const closestGap = formTimes.length > 0 ? defaultGapMinutes(formTimes) * 2 : null;
  const limitWarnings = [
    setMax !== null && setMax < formTimes.length
      ? t('medications.limitsMaxBelowTimes', { max: setMax, count: formTimes.length, refused: formTimes.length - setMax })
      : null,
    setGap !== null && closestGap !== null && setGap > closestGap
      ? t('medications.limitsGapOverTimes', { hours: hours(setGap), gap: hours(closestGap) })
      : null,
  ].filter((text): text is string => text !== null);

  const exp = getExpiryStatus(form.use_before);
  const expiry = exp.status === 'expired' ? t('medications.expiredOn', { date: exp.iso })
    : exp.status !== 'soon' ? null
      : exp.daysLeft === 0 ? t('medications.expiresToday', { date: exp.iso })
        : t('medications.expiresInDays', { days: exp.daysLeft, date: exp.iso });

  const close = () => onClose(!!sent);
  return (
    <FormWindow title={t(stored ? 'medications.edit' : 'medications.addNew')} help={stored?.name} locked={sending} onClose={close}>
      <form onSubmit={handleSubmit} className="min-h-0 flex-1 overflow-y-auto [&>:last-child]:border-t">
        <fieldset disabled={!!sent} className="min-w-0 divide-y divide-outline-variant/50">
          <Part>
            <TextField label={`${t('medications.name')} *`} value={form.name} required placeholder={t('medications.examples.name')}
              onChange={(e) => set({ name: e.target.value })} />
            <Pair>
              <TextField label={t('medications.dosage')} value={form.dosage} placeholder={t('medications.examples.dosage')}
                onChange={(e) => set({ dosage: e.target.value })} />
              <TextField label={t('medications.appearance')} value={form.pill_description} placeholder={t('medications.examples.look')}
                onChange={(e) => set({ pill_description: e.target.value })} />
            </Pair>
            <Pair>
              <Field label={t('medications.doseForm')}>
                {(control) => (
                  <select {...control} value={form.dose_form} onChange={(e) => set({ dose_form: e.target.value as DoseForm })} className={INPUT}>
                    {DOSE_FORMS.map((value) => <option key={value} value={value}>{t(`medications.doseForms.${value}`)}</option>)}
                  </select>
                )}
              </Field>
              <TextField label={t('medications.unitsPerDose')} type="number" min={0.25} max={20} step={0.25} value={form.units_per_dose}
                onChange={(e) => set({ units_per_dose: Number(e.target.value) })} />
            </Pair>
            {/* Reachy records automatically only one tablet/capsule per prompt. */}
            {!(form.dose_form === 'solid_oral' && form.units_per_dose === 1) && <Notice icon="info">{t('medications.reachyConfirmHint')}</Notice>}
          </Part>

          <Part>
            <Pair>
              <TextField label={t('medications.totalPills')} type="number" min={0} value={form.total_pills}
                onChange={(e) => set({ total_pills: parseInt(e.target.value) || 0 })} />
              <TextField label={t('medications.pillsLeft')} type="number" min={0} step={0.25} value={form.pills_remaining}
                onChange={(e) => set({ pills_remaining: parseFloat(e.target.value) || 0 })} />
            </Pair>
          </Part>

          <div ref={timesRef} tabIndex={-1} className="px-gutter-lg py-gutter-lg outline-none">
            <WhenTaken schedule={form.schedule_time} asNeeded={form.as_needed} doseForm={form.dose_form} maxTimes={MAX_TIMES}
              onSchedule={(schedule_time) => set({ schedule_time })} onAsNeeded={(as_needed) => set({ as_needed })} />
          </div>

          {/* Safety limits for overdose protection; blank = the server's default from the schedule */}
          <Part title={t('medications.safetyLimits')}>
            <Pair>
              <TextField label={t('medications.minGapHours')} type="number" inputMode="decimal" min={0.5} max={48} step="any" placeholder={formGap}
                value={form.min_gap_hours} onChange={(e) => set({ min_gap_hours: e.target.value })} />
              <TextField label={t('medications.maxDaily')} type="number" inputMode="numeric" min={1} max={24} step={1}
                placeholder={formTimes.length > 0 ? String(formTimes.length) : t('medications.noLimit')}
                value={form.max_daily} onChange={(e) => set({ max_daily: e.target.value })} />
            </Pair>
            <p className="font-body text-body-md text-on-surface-variant">
              {formTimes.length > 0
                ? t('medications.limitsDefault', { hours: formGap, count: formTimes.length })
                : t('medications.limitsDefaultUnscheduled', { hours: formGap })}
            </p>
            {formTimes.length > 0 ? <p className="font-body text-body-md text-on-surface-variant">{t('medications.limitsPharmacist')}</p>
              : <Notice icon="warning" tone="look">{t('medications.limitsPharmacist')}</Notice>}
            {limitWarnings.map((text) => <Notice key={text} role="status" icon="warning" tone="look">{text}</Notice>)}
          </Part>

          <Part>
            <Field label={t('medications.instructions')}>
              {(control) => <textarea {...control} value={form.instructions} rows={2} placeholder={t('medications.examples.how')}
                onChange={(e) => set({ instructions: e.target.value })} className={INPUT} />}
            </Field>
            <TextField label={t('scan.useBefore')} value={form.use_before} placeholder={t('medications.examples.until')}
              onChange={(e) => set({ use_before: e.target.value })} />
            {expiry && <Notice icon="warning" tone="look">{expiry}</Notice>}
            <Field label={t('medications.warning')}>
              {(control) => <textarea {...control} value={form.warning} rows={2} onChange={(e) => set({ warning: e.target.value })} className={INPUT} />}
            </Field>
          </Part>

          <div className="px-gutter-lg">
            <SwitchRow title={t('medications.active')} checked={form.is_active} onChange={(is_active) => set({ is_active })} />
          </div>

        </fieldset>

        <FormEnd show={(asking && noTime) || formError !== ''}>
          <div ref={endRef} tabIndex={-1} className="flex flex-col gap-gutter-sm outline-none">
            {formError && (
              <Notice role="alert" icon="error" tone="error" action={sent && !stored && (
                <Button look="link" onClick={() => { setAside(sent); onSetAside(form.name); }}>{t('medications.fillAgain')}</Button>
              )}>{formError}</Notice>
            )}
            {asking && noTime ? (
              <WhenAsk doseForm={form.dose_form} onFixed={() => { setAsking(false); goToTimes(); }}
                onNeeded={() => { setAsking(false); set({ as_needed: true }); save(true); }} />
            ) : (
              // On a low screen beside each other: the fields need the height
              <div className="flex flex-col gap-gutter-sm low:flex-row low:items-center low:[&>:first-child]:flex-1">
                <WhenPlan plan={planWords(t, {
                  schedule: form.schedule_time, asNeeded: form.as_needed, practice,
                  active: form.is_active, doseForm: form.dose_form, last: lastReminderDay(form.use_before),
                })} />
                <div className="flex flex-wrap gap-gutter-sm low:w-[45%]">
                  <Button look="filled" type="submit" busy={sending} className="flex-[2_1_8rem]">{t('common.save')}</Button>
                  <Button onClick={close} disabled={sending} className="min-h-[56px] flex-[1_1_7rem]">{t(sent && !sending ? 'common.close' : 'common.cancel')}</Button>
                </div>
              </div>
            )}
          </div>
        </FormEnd>
      </form>
    </FormWindow>
  );
}
