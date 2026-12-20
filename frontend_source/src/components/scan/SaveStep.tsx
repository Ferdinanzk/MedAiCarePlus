import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useSettled } from '../../hooks/useSettled';
import { cardProblem, timesPerDayOf } from '../../lib/scan';
import type { MedicineDraft } from '../../lib/scan';
import { cannotBeTicked, isRenewal, isSettled, isTyped, isUnanswered, type SentBody } from '../../lib/scan-cards';
import { amountText, dayText, join, mealsText, stockText, timesText } from '../../lib/scan-words';
import { verb } from '../../lib/when-words';
import Badge from '../ui/Badge';
import Button from '../ui/Button';
import Card from '../ui/Card';
import Disc from '../ui/Disc';
import FoldCard from '../ui/FoldCard';
import Icon from '../ui/Icon';
import Notice from '../ui/Notice';
import MedicineName from './MedicineName';

const LOOKS = {
  in: { icon: 'check_circle', tone: 'fine' },
  ask: { icon: 'help', tone: 'look' },
  out: { icon: 'do_not_disturb_on', tone: 'quiet' },
  bad: { icon: 'error', tone: 'look' },
} as const;

const HELP = 'font-body text-body-md text-pretty text-on-surface-variant';

/** One medicine of the list: what is sent of it, and what will happen (or happened) to it. Pressed, it opens. */
function Row({ draft, sent, index, seen, today, busy, onOpen }: {
  draft: MedicineDraft; sent: SentBody; index: number; seen: boolean; today: string; busy: boolean; onOpen: () => void;
}) {
  const { t, i18n } = useTranslation();
  const renewal = isRenewal(draft);
  const unanswered = isUnanswered(draft);
  const problem = draft.include && draft.status !== 'saved' && !unanswered ? cardProblem(draft, today) : null;
  const [look, words]: [keyof typeof LOOKS, string] = draft.status === 'saving' ? ['in', t('scan.state.saving')]
    : draft.status === 'saved' ? ['in', t('scan.saved')]
      : draft.status === 'failed' ? (unanswered ? ['ask', t('scan.state.unanswered')] : ['bad', t('scan.state.failed')])
        : draft.kind === 'repeated' ? ['out', t('scan.state.repeated')]
          : draft.kind === 'same_bag' ? ['out', t('scan.state.sameBag')]
            : draft.block ? ['out', t(`scan.state.${draft.block}`)]
              : isSettled(draft) ? ['out', t('scan.state.sameBag')]
                : renewal && !draft.include ? ['ask', t('scan.state.wait')]
                  : !seen ? ['ask', t('scan.state.look')]
                    : !draft.include ? ['out', t('scan.state.out')]
                      : ['in', renewal ? t('scan.state.renew') : t('scan.state.in')];
  // The most a day belongs to a medicine taken when needed: it is what keeps it safe.
  const needed = sent.prescription_meta.as_needed
    && (sent.max_daily_doses ? t('when.neededMax', { count: sent.max_daily_doses, ...verb(sent.dose_form) }) : t('when.needed', verb(sent.dose_form)));
  const when = renewal && timesPerDayOf(draft) === 0 ? t('scan.asBefore') : join(t, [timesText(t, sent), mealsText(t, sent)], true);
  const how = join(t, [sent.dosage && t('scan.strengthWith', { text: sent.dosage }), t('scan.each', { amount: amountText(t, sent) }),
    needed, when, draft.stock.trim() !== '' && t('scan.inAll', { amount: stockText(t, sent) }), sent.use_before && t('scan.until', { date: dayText(t, sent.use_before, i18n.language) })]);
  return (
    <Card as="li" id={`scan-card-${index}`} soft edge={look === 'in' ? 'now' : 'none'}>
      <button type="button" onClick={onOpen} disabled={busy}
        className="-m-gutter-lg flex flex-col gap-gutter-sm rounded-xl p-gutter-lg text-left active:opacity-60">
        <span className="flex w-full flex-wrap items-start justify-between gap-gutter-sm">
          <span className="min-w-0 flex-[1_1_10rem] font-title text-title-lg text-on-surface">
            {draft.name.trim() ? <MedicineName name={draft.name} /> : t(isTyped(draft) ? 'scan.newMedicine' : 'scan.nameNotRead')}
          </span>
          <Badge tone={LOOKS[look].tone} icon={LOOKS[look].icon} small>{words}</Badge>
        </span>
        <span className="flex w-full items-end justify-between gap-gutter-sm">
          <span className="min-w-0 flex-1 font-body text-body-md tabular-nums text-on-surface-variant [overflow-wrap:anywhere] [word-break:keep-all]">
            {!cannotBeTicked(draft) && how}
          </span>
          <Icon name="chevron_right" className="text-title-lg text-primary" />
        </span>
      </button>
      {(problem || draft.status === 'failed' || (isSettled(draft) && draft.kind !== 'same_bag')) && (
        <div className="flex flex-col gap-gutter-sm">
          {problem && <Notice icon="error" tone="error">{t(`scan.problems.${problem}`)}</Notice>}
          {draft.status === 'failed' && <Notice icon="error" tone="error">{t(draft.errorKey ?? 'scan.saveOneFailed', { button: t('common.save') })}</Notice>}
          {isSettled(draft) && draft.kind !== 'same_bag' && <Notice icon="error" tone="error">{t('scan.renewSameBag')}</Notice>}
        </div>
      )}
    </Card>
  );
}

/** Step 3: every medicine once more in a line of its own, then save; afterwards, what happens next. */
export default function SaveStep({
  drafts, sentOf, today, selected, savedCount, waitingCount, reminders, allSaved, saving, discarding, error, details, isSeen,
  onOpen, onSave, onAdd, onScanAnother, lineLists, discard,
}: {
  drafts: MedicineDraft[]; sentOf: (draft: MedicineDraft) => SentBody; today: string;
  selected: number; savedCount: number; waitingCount: number; allSaved: boolean;
  /** Which of the medicines to save (or saved) have dose times: only those remind. */
  reminders: 'all' | 'some' | 'none';
  saving: boolean; discarding: boolean; error: string;
  details: [string, string][];
  isSeen: (draft: MedicineDraft) => boolean;
  onOpen: (index: number) => void; onSave: () => void;
  /** Only on a LINE list: type a medicine the photo missed. */
  onAdd?: () => void;
  onScanAnother: () => void;
  /** Other photos that came on LINE and wait. */
  lineLists: ReactNode;
  discard: ReactNode;
}) {
  const { t } = useTranslation();
  const busy = saving || discarding;
  // It can come up under the button that went on from the last medicine: one tap more must not save an unread list
  const settled = useSettled('list');
  const another = (
    <Button icon="photo_camera" onClick={onScanAnother} disabled={saving} className="w-full">{t(allSaved ? 'scan.scanAnother' : 'scan.startOver')}</Button>
  );
  return (
    <div className="flex flex-col gap-gutter-md">
      {allSaved && (
        <Card as="div" raised className="items-center text-center">
          <Disc icon="check_circle_fill" tone="full" size="lg" />
          <div role="status" className="flex w-full flex-col gap-gutter-sm">
            <p className="font-headline text-headline-md text-balance text-on-surface">{t('scan.savedAll', { count: savedCount })}</p>
            <p className="font-body text-body-lg text-pretty text-on-surface-variant">{t(`scan.reminders.${reminders}`)}</p>
            <p className={HELP}>{t('scan.savedNext')}</p>
            {waitingCount > 0 && <Notice icon="help" tone="look" className="text-left"><span className="font-label text-label-md text-on-surface">{t('scan.renewalsWaiting', { count: waitingCount })}</span></Notice>}
          </div>
          <Button look="filled" icon="medication" to="/medications" className="w-full">{t('scan.viewMedications')}</Button>
          {another}
        </Card>
      )}

      <ul className="flex flex-col gap-gutter-md">
        {drafts.map((draft, index) => (
          <Row key={index} draft={draft} sent={sentOf(draft)} index={index} seen={isSeen(draft)} today={today} busy={busy} onOpen={() => onOpen(index)} />
        ))}
      </ul>

      {onAdd && !allSaved && (
        <Button icon="add_circle" onClick={onAdd} disabled={busy} className="w-full">{t('scan.addMedicine')}</Button>
      )}

      {!allSaved && (
        <div className="flex flex-col gap-gutter-sm">
          {error && <Notice role="alert" icon="error" tone="error">{error}</Notice>}
          <Button look="filled" busy={saving} asleep={!settled} onClick={onSave} disabled={busy || selected === 0} className="w-full">
            {t(saving ? 'scan.saving' : 'scan.addSelected', { count: selected })}
          </Button>
          {selected > 0 && <p className={`${HELP} pb-gutter-xs text-center`}>{t('scan.savedThen')}<br />{t(`scan.reminders.${reminders}`)}</p>}
          {another}
          {discard}
        </div>
      )}

      {lineLists}

      {details.length > 0 && (
        <FoldCard icon="description" title={t('scan.details')}>
          <dl className="flex flex-col gap-gutter-sm">
            {details.map(([label, value]) => (
              <div key={label} className="flex flex-wrap gap-x-gutter-md">
                <dt className="basis-24 font-body text-body-md text-on-surface-variant">{label}</dt>
                <dd className="min-w-0 flex-1 basis-40 font-label text-label-md text-on-surface [overflow-wrap:anywhere]">{value}</dd>
              </div>
            ))}
          </dl>
        </FoldCard>
      )}
    </div>
  );
}
