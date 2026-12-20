import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate } from 'react-router-dom';
import MedicineCard, { StoppedMedicine } from '../components/MedicineCard';
import MedicineForm from '../components/MedicineForm';
import RefillWindow from '../components/RefillWindow';
import Button from '../components/ui/Button';
import { ConfirmWindow } from '../components/ui/Dialog';
import { PageTitle, SectionTitle } from '../components/ui/Heading';
import Notice from '../components/ui/Notice';
import Row from '../components/ui/Row';
import { Empty, Failed, Loading } from '../components/ui/States';
import { useQuestion } from '../components/ui/useQuestion';
import { useNow } from '../hooks/useNow';
import { useOverdoseProtection } from '../hooks/useOverdoseProtection';
import { fetchWithin } from '../lib/api-deadline';
import { medBlock } from '../lib/doses';
import { getFaceAuthHeaders } from '../lib/face-auth';
import { goneIsDone } from '../lib/gone';
import { amount, medicationOf, type Medication } from '../lib/medicines';
import { clockTimes } from '../lib/when-taken';

/** The list, or null when it could not be read: that is said, never shown as an old list or an empty one. */
async function readMedications(): Promise<Medication[] | null> {
  const { ok, body } = await fetchWithin('/api/medications', { headers: getFaceAuthHeaders() });
  return ok && Array.isArray(body) ? body.map(medicationOf) : null;
}

const GRID = 'grid grid-cols-1 items-start gap-gutter-lg lg:grid-cols-2';

/** "My medicines": each medicine once, with everything that can be done with it; a form, a refill or "are you sure?" in a
 *  window over the list. */
export default function Medications() {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const location = useLocation();
  const [medications, setMedications] = useState<Medication[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [form, setForm] = useState<{ medicine: Medication | null; atTimes?: boolean; back?: boolean } | null>(null);
  const [supplyFor, setSupplyFor] = useState<Medication | null>(null);
  const asked = useQuestion<{ what: 'stop' | 'delete'; med: Medication }>(({ what, med }) => `${what} ${med.id}`);
  const [resuming, setResuming] = useState<number | null>(null);
  const [notice, setNotice] = useState<{ text: string; bad?: boolean } | null>(null);
  const now = useNow();
  const protection = useOverdoseProtection();

  // An older answer never takes the place of a newer one.
  const latest = useRef(0);
  const show = (read: number, list: Medication[] | null) => {
    if (read !== latest.current) return;
    if (list) setMedications(list);
    setFailed(list === null);
    setLoading(false);
  };
  const fetchMedications = async () => {
    const read = ++latest.current;
    show(read, await readMedications());
  };
  /** Reads the list again with nothing of the old one in sight: what stood there may not be true any more. */
  const reload = () => {
    setFailed(false);
    setLoading(true);
    void fetchMedications();
  };

  useEffect(() => {
    let here = true;
    // The timetable's "change the time" asks for one medicine, and gets the way back to it.
    const wanted = (location.state as { times?: number } | null)?.times;
    const read = ++latest.current;
    readMedications().then((list) => {
      show(read, list);
      const medicine = here && list?.find((med) => med.id === wanted);
      // An answer never takes the place of a form that is open: what is typed there belongs to its own medicine.
      if (medicine) setForm((open) => open ?? { medicine, atTimes: true, back: true });
    });
    return () => { here = false; };
  }, [location.state]);

  /** `changed`: something was stored, or may have been. */
  const closeForm = (changed: boolean) => {
    if (form?.back) {
      navigate(-1);
      return;
    }
    setForm(null);
    if (changed) reload();
  };

  const closeRefill = (changed: boolean) => {
    setSupplyFor(null);
    if (changed) reload();
  };

  /** The person stopped waiting for an answer: what the list says now comes first, then they can fill it in again. */
  const lookFirst = (text: string) => {
    setNotice({ text, bad: true });
    setForm(null);
    closeRefill(true);
  };

  const post = (url: string, body?: unknown) => fetch(url, {
    method: 'POST',
    headers: { ...getFaceAuthHeaders(), 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  }).catch(() => null);

  /** What the window asked about, done; the list is read again before the window goes. */
  const change = async (med: Medication, send: () => Promise<Response | null>) => {
    setNotice(null);
    let kept = false;
    const answer = await asked.send(async () => {
      const resp = goneIsDone(await send());
      kept = resp?.status === 409;   // it has a history, so it stays among the stopped ones: an answer, not a failure
      await fetchMedications();
      return kept || !!resp?.ok;
    }, true);
    if (kept) setNotice({ text: t('medications.historyKept', { name: med.name }) });
    else if (answer === 'failed') setNotice({ text: t('dashboard.actionFailed'), bad: true });
    else if (answer === 'done') setNotice((now) => (now?.bad ? null : now));   // an earlier press worked after all
  };
  const stop = (med: Medication) => change(med, () => post(`/api/medications/${med.id}/archive`));
  const remove = (med: Medication) => change(med, () =>
    fetch(`/api/medications/${med.id}`, { method: 'DELETE', headers: getFaceAuthHeaders() }).catch(() => null));

  const resume = async (med: Medication) => {
    setResuming(med.id);
    setNotice(null);
    if (!(await fetchWithin(`/api/medications/${med.id}/reactivate`, { method: 'POST', headers: getFaceAuthHeaders() })).ok) setNotice({ text: t('dashboard.actionFailed'), bad: true });
    await fetchMedications();
    setResuming(null);
  };

  const handleTakeNow = (med: Medication) => {
    if (med.pills_remaining < Number(med.units_per_dose ?? 1) || medBlock(med.id, now, protection !== false)) return;
    navigate(`/intake?med=${med.id}&start=1`);
  };

  // Each medicine once, by its first time of the day; those without a time last.
  const firstTime = (med: Medication) => clockTimes(med.schedule_time)[0] ?? '99';
  const activeMeds = medications.filter((m) => m.is_active).sort((x, y) => firstTime(x).localeCompare(firstTime(y)));
  const inactiveMeds = medications.filter((m) => !m.is_active);
  const listed = !loading && !failed;
  const asking = asked.about;

  return (
    <div className="flex flex-col gap-section">
      <div className="flex flex-col gap-gutter-md">
        <div className="flex flex-col gap-gutter-md lg:flex-row lg:flex-wrap lg:items-center lg:justify-between">
          <div className="flex flex-col gap-gutter-xs">
            <PageTitle>{t('medications.title')}</PageTitle>
            <p className="font-body text-body-md tabular-nums text-on-surface-variant">
              {t('medications.today', {
                date: new Date(now).toLocaleDateString(i18n.language, { year: 'numeric', month: 'long', day: 'numeric' }),
                weekday: new Date(now).toLocaleDateString(i18n.language, { weekday: 'long' }),
              })}
            </p>
          </div>
          {/* Only beside the list: the medicine could be in it already. */}
          {listed && <Button look="strong" icon="add_circle" onClick={() => setForm({ medicine: null })} className="w-full lg:w-auto">{t('medications.addNew')}</Button>}
        </div>
        {notice && (
          <Notice role={notice.bad ? 'alert' : 'status'} icon={notice.bad ? 'error' : 'check_circle'} tone={notice.bad ? 'error' : 'fine'}
            action={<Button look="link" onClick={() => setNotice(null)}>{t('common.close')}</Button>}>
            {notice.text}
          </Notice>
        )}
      </div>

      {loading && <Loading />}
      {failed && (
        <Failed title={t('medications.failed')} onRetry={reload}>
          {t('medications.failedHelp')}
        </Failed>
      )}
      {listed && medications.length === 0 && (
        <Empty icon="medication" title={t('common.noMedications')} action={<Button icon="photo_camera" to="/scan">{t('menu.scan')}</Button>}>
          {t('medications.emptyHelp')}
        </Empty>
      )}
      {listed && activeMeds.length > 0 && (
        <section aria-label={t('medications.title')} className={GRID}>
          {activeMeds.map((med) => (
            <MedicineCard key={med.id} med={med} now={now} guarded={protection !== false} onTake={() => handleTakeNow(med)}
              onRefill={() => setSupplyFor(med)} onEdit={() => setForm({ medicine: med })}
              onSetTime={() => setForm({ medicine: med, atTimes: true })} onStop={() => asked.ask({ what: 'stop', med })} />
          ))}
        </section>
      )}
      {listed && medications.length > 0 && (
        <Row to="/schedule" icon="calendar_month" tone="info" title={t('schedule.title')}>{t('medications.scheduleHelp')}</Row>
      )}
      {/* Stopped medicines: history kept; resume or (with no history) delete */}
      {listed && inactiveMeds.length > 0 && (
        <section aria-labelledby="stopped" className="flex flex-col gap-gutter-sm">
          <SectionTitle id="stopped">{t('medications.stopped')}</SectionTitle>
          <div className={GRID}>
            {inactiveMeds.map((med) => (
              <StoppedMedicine key={med.id} med={med} busy={resuming === med.id} onResume={() => void resume(med)}
                onEdit={() => setForm({ medicine: med })} onDelete={() => asked.ask({ what: 'delete', med })} />
            ))}
          </div>
        </section>
      )}

      {form && (
        <MedicineForm key={form.medicine?.id ?? 'new'} medicine={form.medicine} atTimes={form.atTimes} onClose={closeForm}
          onSetAside={(name) => lookFirst(t('medications.newUnsure', { name }))} />
      )}
      {supplyFor && (
        <RefillWindow key={supplyFor.id} med={supplyFor} onClose={closeRefill} onStored={(quantity) => {
          setNotice({ text: t('medications.supplyAdded', { quantity: amount(quantity), name: supplyFor.name }) });
          closeRefill(true);
        }} onSetAside={(quantity) => lookFirst(t('medications.refillUnsure', { quantity, name: supplyFor.name }))} />
      )}
      {asking?.what === 'stop' && (
        <ConfirmWindow question={asked} title={t('medications.stopAsk', { name: asking.med.name })} yes={t('medications.stop')} no={t('medications.keep')}
          onYes={() => void stop(asking.med)}>{t('medications.stopHelp')}</ConfirmWindow>
      )}
      {asking?.what === 'delete' && (
        <ConfirmWindow danger question={asked} title={t('medications.deleteAsk', { name: asking.med.name })} yes={t('common.delete')} no={t('medications.keep')}
          onYes={() => void remove(asking.med)}>{t('medications.deleteHelp')}</ConfirmWindow>
      )}
    </div>
  );
}
