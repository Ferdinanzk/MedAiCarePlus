import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { amount, type Medication } from '../lib/medicines';
import { newId } from '../lib/request-id';
import { saveOf, send, setAside, unanswered, whyWaiting } from '../lib/unanswered';
import Button from './ui/Button';
import Dialog from './ui/Dialog';
import { TextField } from './ui/Field';
import Notice from './ui/Notice';

interface Values { quantity: string; note: string }

/** A new supply of a medicine: how much, and a note. From the moment it is sent its values are locked until the server has
 *  spoken about it, also when the window is closed and opened again: they may be stored already. */
export default function RefillWindow({ med, onClose, onStored, onSetAside }: {
  med: Medication;
  /** `changed`: it may have been stored. */
  onClose: (changed: boolean) => void;
  /** What was added, in the server's words. */
  onStored: (quantity: number) => void;
  /** The person does not wait for the answer any longer. */
  onSetAside: (quantity: string) => void;
}) {
  const { t } = useTranslation();
  const form = useId();
  const box = useRef<HTMLFormElement>(null);
  const [requestId] = useState(newId);
  const about = `refill ${med.id}`;
  // On its way, or without an answer.
  const [save, setSave] = useState(() => unanswered<Values>(about));
  const [sending, setSending] = useState(false);
  const [quantity, setQuantity] = useState(save?.values.quantity ?? String(med.total_pills || 30));
  const [note, setNote] = useState(save?.values.note ?? '');
  const waiting = (status: number | null) => t(whyWaiting(status), { button: t('medications.addSupply') });
  const [error, setError] = useState(() => (save ? waiting(save.status) : ''));

  // Its fields and buttons sleep now: the keyboard waits on the window, not on the page under it.
  useEffect(() => { if (save) box.current?.focus(); }, [save, sending]);
  // In very large text the sentence is below the edge of the window.
  useEffect(() => { if (error) box.current?.lastElementChild?.scrollIntoView({ block: 'nearest' }); }, [error]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const added = Math.round(Number(quantity) * 100) / 100;
    if (sending || !(added > 0)) return;
    const sent = save ?? saveOf({
      about, url: `/api/medications/${med.id}/supply`, body: { quantity: added, note: note || null }, values: { quantity, note }, id: requestId,
    });
    setError('');
    setSave(sent);
    setSending(true);
    const answer = await send(sent);
    if (answer.state === 'stored') {
      onStored((answer.body as { quantity: number }).quantity);
      return;
    }
    setSending(false);
    if (answer.state === 'unanswered') {
      setError(waiting(answer.status));
      return;
    }
    setSave(undefined);
    setError(t(answer.status === 401 ? 'scan.notLoggedIn' : 'dashboard.actionFailed'));
  };

  const close = () => onClose(!!save);
  return (
    <Dialog title={t('medications.supplyTitle', { name: med.name })} icon="add_box" locked={sending} onClose={close} buttons={(
      <>
        <Button disabled={sending} onClick={close}>{t(save && !sending ? 'common.close' : 'common.cancel')}</Button>
        <Button look="filled" type="submit" form={form} busy={sending}>{t('medications.addSupply')}</Button>
      </>
    )}>
      <form id={form} ref={box} tabIndex={-1} onSubmit={submit} className="flex flex-col gap-gutter-md outline-none">
        <fieldset disabled={!!save} className="flex min-w-0 flex-col gap-gutter-md">
          <p className="tabular-nums">{t('medications.supplyCurrent', { amount: amount(med.pills_remaining) })}</p>
          <TextField label={t('medications.supplyQuantity')} type="number" inputMode="decimal" min={0.5} max={9999} step={0.5} required
            value={quantity} onChange={(e) => setQuantity(e.target.value)} />
          <TextField label={t('medications.supplyNote')} maxLength={200} value={note} placeholder={t('medications.supplyNotePlaceholder')}
            onChange={(e) => setNote(e.target.value)} />
        </fieldset>
        {error && (
          <Notice role="alert" icon="error" tone="error"
            action={save && <Button look="link" onClick={() => { setAside(save); onSetAside(quantity); }}>{t('medications.fillAgain')}</Button>}>
            {error}
          </Notice>
        )}
      </form>
    </Dialog>
  );
}
