import { useTranslation } from 'react-i18next';
import { getExpiryStatus } from '../lib/expiry';
import { blockLabel, medBlock } from '../lib/doses';
import { doseAmount } from '../lib/dose-words';
import { amount, hours, type Medication } from '../lib/medicines';
import { clockTimes, isAsNeeded, isPractice, lacksTime } from '../lib/when-taken';
import { scheduleWords, verb } from '../lib/when-words';
import Badge from './ui/Badge';
import Button from './ui/Button';
import Card, { Fact, Panel } from './ui/Card';
import { Fold } from './ui/FoldCard';

const REFILL_SOON_DAYS = 7;

/** The strength, when the name does not say it already, and how much each time. */
function Amount({ med }: { med: Medication }) {
  const { t } = useTranslation();
  return (
    <p className="font-body text-body-lg text-on-surface-variant [overflow-wrap:anywhere]">
      {doseAmount({ ...med, units_per_dose: Number(med.units_per_dose ?? 1), dose_form: med.dose_form ?? 'solid_oral' }, t)}
    </p>
  );
}

/** The last day: of the course (its reminders end), or of the medicine itself (it expires). */
function LastDay({ med }: { med: Medication }) {
  const { t } = useTranslation();
  if (!med.use_before) return null;
  const exp = getExpiryStatus(med.use_before);
  if (med.prescription_meta?.course_end === med.use_before) {
    // A scanned course: the date ends its reminders. Reaching it is not the medicine expiring.
    return (
      <Fact icon="calendar_month">
        {t(exp.status === 'expired' ? 'medications.courseEndedOn' : 'medications.courseEnds', { date: exp.iso ?? med.use_before })}
      </Fact>
    );
  }
  const alert = exp.status === 'expired' ? t('medications.expiredOn', { date: exp.iso })
    : exp.status !== 'soon' ? ''
      : exp.daysLeft === 0 ? t('medications.expiresToday', { date: exp.iso })
        : t('medications.expiresInDays', { days: exp.daysLeft, date: exp.iso });
  return (
    <Fact icon={alert ? 'event_busy' : 'calendar_month'} look={alert !== ''}>
      <span className="block">{t('medications.useBefore', { date: med.use_before })}</span>
      {alert && <Badge tone="look" icon="warning" small className="mt-gutter-xs">{alert}</Badge>}
    </Fact>
  );
}

/** One medicine of "My medicines": when, how, how much is left, and what can be done with it. */
export default function MedicineCard({ med, now, guarded, onTake, onRefill, onEdit, onSetTime, onStop }: {
  med: Medication; now: number;
  /** Overdose protection is on. */
  guarded: boolean;
  onTake: () => void; onRefill: () => void; onEdit: () => void; onSetTime: () => void; onStop: () => void;
}) {
  const { t } = useTranslation();
  const canTake = med.pills_remaining >= Number(med.units_per_dose ?? 1);
  // A Take Now the server refused (too soon, daily maximum) stays labelled until it is allowed again.
  const block = medBlock(med.id, now, guarded);
  const lowSupply = med.days_left != null && med.days_left <= REFILL_SOON_DAYS;
  const doseForm = med.dose_form ?? 'solid_oral';
  const times = clockTimes(med.schedule_time).length;
  const asNeeded = isAsNeeded(med.prescription_meta);
  const practice = isPractice(med.prescription_meta);
  const when = times > 0 ? scheduleWords(t, med.schedule_time, doseForm)
    : asNeeded ? t('when.neededOnly', verb(doseForm)) : t('medications.unscheduled');
  const limits = [
    med.min_interval_minutes != null ? t('medications.limitGap', { hours: hours(med.min_interval_minutes) }) : null,
    med.max_daily_doses != null ? t('medications.limitDaily', { count: med.max_daily_doses }) : null,
  ].filter(Boolean).join(' · ');
  const takeLabel = !canTake ? t('intake.cannotTake') : block ? blockLabel(block, t) : t('intake.take');
  const supply = med.days_left != null && med.run_out_date && t('medications.daysLeft', { days: med.days_left, date: med.run_out_date });
  const more = [
    ['appearance', med.pill_description],
    ['purpose', med.prescription_meta?.clinical_uses ?? med.prescription_meta?.purpose],
  ];
  return (
    <Card as="article" raised>
      <header className="flex flex-col gap-gutter-xs">
        <h2 className="font-headline text-headline-md text-balance text-on-surface [overflow-wrap:anywhere]">{med.name}</h2>
        <Amount med={med} />
        {practice && <Badge tone="info" small className="self-start">{t('medications.demoOnly')}</Badge>}
      </header>

      <Panel>
        <div className="flex flex-col gap-gutter-sm">
          {lacksTime({ times, asNeeded, practice }) ? (
            <Fact icon="schedule" look>
              <Badge tone="look" icon="warning" small>{t('when.noTime')}</Badge>
              <Button icon="schedule" onClick={onSetTime} aria-label={`${t('when.setTime')}: ${med.name}`} className="mt-gutter-sm w-full">{t('when.setTime')}</Button>
            </Fact>
          ) : (
            <Fact icon="schedule">
              <span className="tabular-nums">{when}</span>
              {asNeeded && times > 0 && <span className="block">{t('when.needed', verb(doseForm))}</span>}
            </Fact>
          )}
          {med.instructions?.trim() && <Fact icon="restaurant"><span className="whitespace-pre-wrap">{med.instructions}</span></Fact>}
          <Fact icon="inventory_2" look={lowSupply}>
            <span className="block tabular-nums">{t('medications.left', { left: amount(med.pills_remaining), total: med.total_pills })}</span>
            {supply && (lowSupply ? <Badge tone="look" icon="warning" small className="mt-gutter-xs tabular-nums">{supply}</Badge>
              : <span className="block tabular-nums text-on-surface-variant">{supply}</span>)}
          </Fact>
          <LastDay med={med} />
          {med.warning && <Fact icon="warning" look><span className="whitespace-pre-wrap">{med.warning}</span></Fact>}
        </div>
      </Panel>

      <footer className="flex flex-col gap-gutter-sm">
        <Button look="filled" icon="photo_camera" onClick={onTake} disabled={!canTake || !!block} aria-label={`${takeLabel}: ${med.name}`} className="w-full">{takeLabel}</Button>
        <div className="grid grid-cols-[repeat(auto-fit,minmax(5rem,1fr))] gap-gutter-sm">
          <Button look={lowSupply ? 'smallNow' : 'small'} icon="add_box" onClick={onRefill} aria-label={`${t('medications.addSupply')}: ${med.name}`}>{t('medications.short.addSupply')}</Button>
          <Button look="small" icon="edit" onClick={onEdit} aria-label={`${t('medications.edit')}: ${med.name}`}>{t('common.edit')}</Button>
          <Button look="small" icon="pause_circle" onClick={onStop} aria-label={`${t('medications.stop')}: ${med.name}`}>{t('medications.short.stop')}</Button>
        </div>
      </footer>

      <Fold place="-my-gutter-sm" title={t('medications.more')}>
        <dl className="flex flex-col gap-gutter-sm font-body text-body-md text-on-surface">
          {more.map(([label, value]) => (
            <div key={String(label)}>
              <dt className="font-label text-label-md">{t(`medications.${label}`)}</dt>
              <dd className="whitespace-pre-wrap [overflow-wrap:anywhere]">{typeof value === 'string' && value.trim() ? value : t('medications.notRecorded')}</dd>
            </div>
          ))}
          {limits && <div><dt className="font-label text-label-md">{t('medications.limits')}</dt><dd>{limits}</dd></div>}
        </dl>
      </Fold>
    </Card>
  );
}

/** A stopped medicine: its history is kept; it can come back, or go when there is no history. */
export function StoppedMedicine({ med, busy, onResume, onEdit, onDelete }: {
  med: Medication; busy: boolean; onResume: () => void; onEdit: () => void; onDelete: () => void;
}) {
  const { t } = useTranslation();
  return (
    <Card as="article" soft>
      <div>
        <h3 className="font-title text-title-lg text-on-surface [overflow-wrap:anywhere]">{med.name}</h3>
        <Amount med={med} />
      </div>
      <div className="flex flex-wrap gap-gutter-sm">
        <Button look="small" icon="refresh" busy={busy} onClick={onResume} aria-label={`${t('medications.resume')}: ${med.name}`} className="flex-auto">{t('medications.resume')}</Button>
        <Button look="small" icon="edit" onClick={onEdit} aria-label={`${t('medications.edit')}: ${med.name}`} className="flex-auto">{t('common.edit')}</Button>
        <Button look="small" icon="delete" onClick={onDelete} aria-label={`${t('common.delete')}: ${med.name}`} className="flex-auto">{t('common.delete')}</Button>
      </div>
    </Card>
  );
}
