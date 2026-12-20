import { useTranslation } from 'react-i18next';
import type { ActiveMedicine, MedicineDraft } from '../../lib/scan';
import type { SentBody } from '../../lib/scan-cards';
import { dayText, renewalChanges } from '../../lib/scan-words';
import Button from '../ui/Button';
import Notice from '../ui/Notice';

/** What renewing would do: the pills, the last day and, on a "check first" card, each value that changes. */
export default function RenewalBox({ draft, sent, medicines, refill, added, onPickAgain }: {
  draft: MedicineDraft; sent: SentBody; medicines: ActiveMedicine[];
  /** The day of the medicine's newest refill ('' when it has none, undefined while unknown), and the day it was added. */
  refill?: string; added?: string;
  onPickAgain?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const { renewal } = draft;
  if (!renewal) return null;
  const day = (iso: string) => dayText(t, iso, i18n.language);
  const tablets = sent.dose_form === 'solid_oral';
  const pills = (count: number) => Math.round(count * 100) / 100;
  // A blocked renewal cannot be ticked: only the block's own text speaks; its figures stay here.
  const notice = draft.block ? null : draft.kind === 'renew' ? 'scan.kindRenew' : 'scan.kindRenewCheck';
  return (
    <Notice icon="add_box" title={notice && <span className="font-label text-label-md">{t(notice)}</span>} action={onPickAgain && <Button look="link" onClick={onPickAgain}>{t('scan.pickAgain')}</Button>}>
      <div className="flex flex-col gap-gutter-xs pt-gutter-xs text-on-surface">
        <p>{t(tablets ? 'scan.renewPills' : 'scan.renewDoses', {
          old: renewal.oldPills, add: sent.pills_remaining, new: pills(renewal.oldPills + sent.pills_remaining),
        })}</p>
        {sent.use_before && (
          <p>{renewal.oldLastDay
            ? t('scan.renewLastDay', { old: day(renewal.oldLastDay), new: day(sent.use_before) })
            : t('scan.renewLastDayNew', { new: day(sent.use_before) })}</p>
        )}
        {renewalChanges(t, draft, sent, medicines).map((line) => <p key={line}>{line}</p>)}
        {refill && <p>{t('scan.lastRefill', { date: day(refill) })}</p>}
        {refill === '' && added && <p>{t('scan.addedOn', { date: day(added) })}</p>}
      </div>
    </Notice>
  );
}
