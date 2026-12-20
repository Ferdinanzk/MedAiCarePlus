import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { ClosedSlots, OpenSlot } from '../components/TodaySlot';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import { PageTitle, SectionTitle } from '../components/ui/Heading';
import Notice from '../components/ui/Notice';
import { Empty, Failed, Loading } from '../components/ui/States';
import { DAY_PARTS, dayPart, dayPlan, timesLeft, type DayPart, type TimeSlot } from '../lib/day-plan';
import { getFaceAuthHeaders } from '../lib/face-auth';
import { useNow } from '../hooks/useNow';
import { useOverdoseProtection } from '../hooks/useOverdoseProtection';
import { useTodayDoses, type TodayMedication } from '../hooks/useTodayDoses';

type Slot = TimeSlot<TodayMedication>;
const isNow = (slot: Slot) => slot.kind === 'now';

/** Everything of this time was taken: nothing to know but that. */
const allTaken = (slot?: Slot) => slot?.kind === 'closed' && slot.doses.every(({ state }) => state === 'taken');

/** The slots of one part of the day: times when everything was taken, one after another, share one quiet card. The time to
 *  take a medicine now comes first. */
function cardsOf(slots: Slot[]): Slot[][] {
  return [...slots.filter(isNow), ...slots.filter((slot) => !isNow(slot))].reduce<Slot[][]>((cards, slot) => {
    const last = cards[cards.length - 1];
    if (allTaken(slot) && allTaken(last?.[0])) last.push(slot);
    else cards.push([slot]);
    return cards;
  }, []);
}

/** The whole day: the part with the medicine to take now stands first, then the others in the order of the day. The first
 *  page shows only the next medicine. */
export default function Today() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  // Ticks, so a dose that becomes due while the page is open is enabled without a reload.
  const now = useNow();
  const protection = useOverdoseProtection();
  const { medications, loading, failed, refresh, actionError, busyDose, skipDose, confirmDose } = useTodayDoses();
  const [manualReminderBusy, setManualReminderBusy] = useState(false);
  const [manualReminderNotice, setManualReminderNotice] = useState('');

  const sendManualReminder = async () => {
    setManualReminderBusy(true);
    setManualReminderNotice('');
    const authHeaders = getFaceAuthHeaders();
    try {
      const resp = await fetch('/api/notify/manual-reminder', {
        method: 'POST',
        headers: authHeaders,
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.detail || 'send_failed');
      setManualReminderNotice(t('dashboard.reminderSent', { count: body.sent }));
    } catch (error) {
      const detail = error instanceof Error ? error.message : '';
      setManualReminderNotice(detail === 'no_linked_line'
        ? t('dashboard.reminderNoLine') : t('dashboard.reminderFailed'));
    } finally {
      setManualReminderBusy(false);
    }
  };

  const plan = dayPlan(medications, now, protection !== false);
  const parts = new Map<DayPart | null, Slot[]>();
  for (const slot of plan) {
    const part = slot.at ? dayPart(slot.at) : null;
    parts.set(part, [...(parts.get(part) ?? []), slot]);
  }
  const inOrder = [...DAY_PARTS, null].filter((part) => parts.has(part));
  const current = inOrder.filter((part) => parts.get(part)!.some(isNow));
  const others = inOrder.filter((part) => !current.includes(part));
  const left = [...new Set(timesLeft(plan).map(({ at }) => (at ? t(`today.parts.${dayPart(at)}`) : t('today.noTime'))))];
  const taken = medications.filter(({ status }) => status === 'taken').length;
  const waiting = medications.filter(({ status }) => status === 'pending_confirmation').length;
  const known = !loading && !failed && medications.length > 0;

  const section = (part: DayPart | null) => (
    <section key={part ?? 'none'} aria-label={part ? undefined : t('today.noTime')} className="flex flex-col gap-gutter-sm">
      {part && <SectionTitle>{t(`today.parts.${part}`)}</SectionTitle>}
      {cardsOf(parts.get(part)!).map((slots) => (slots[0].kind === 'closed'
        ? <ClosedSlots key={slots[0].doses[0].dose.id} slots={slots} />
        : <OpenSlot key={slots[0].doses.reduce((least, { dose }) => Math.min(least, dose.id), Infinity)} slot={slots[0]}
            busyDose={busyDose} onStart={(dose) => navigate(`/intake?intake=${dose.id}&start=1`)}
            onSkip={(dose) => void skipDose(dose)} onConfirm={(dose, answer) => void confirmDose(dose, answer)} />))}
    </section>
  );

  return (
    <div className="mx-auto flex max-w-xl flex-col gap-section lg:max-w-none">
      <div className="flex flex-col gap-gutter-sm">
        <PageTitle badge={known && <Badge tone="fine">{t('today.taken', { taken, total: medications.length })}</Badge>}
          // One that waits for an answer may have to be taken after all: then the day is not over.
          help={known && (left.length > 0 ? t('today.left', { parts: left.join(t('today.comma')) })
            : waiting > 0 ? t('home.waiting', { count: waiting })
              : taken === medications.length ? t('home.allTaken') : t('home.noMore'))}>
          {t('menu.today')}
        </PageTitle>
        {actionError && <Notice role="alert" icon="error" tone="error">{actionError}</Notice>}
        {protection === false && (
          <Notice role="status" icon="info" tone="look"
            action={<Button look="link" to="/settings/reminders" end="chevron_right">{t('family.goToSettings')}</Button>}>
            {t('overdose.offNotice')}
          </Notice>
        )}
      </div>

      {loading ? <Loading /> : failed ? (
        // As on the first page: never guess from an old answer, somebody could take a medicine twice.
        <Failed title={t('home.unknown')} onRetry={() => void refresh()}>{t('home.unknownHelp')}</Failed>
      ) : medications.length === 0 ? (
        <Empty icon="medication" title={t('dashboard.noMedications')}
          action={<Button look="filled" icon="add_circle" to="/medications">{t('medications.addNew')}</Button>} />
      ) : (
        <div className={`flex flex-col gap-section lg:grid lg:items-start lg:gap-x-gutter-lg ${current.length > 0 ? 'lg:grid-cols-[7fr_5fr]' : 'lg:grid-cols-2'}`}>
          {current.map(section)}
          {current.length > 0 ? <div className="flex min-w-0 flex-col gap-section">{others.map(section)}</div> : others.map(section)}
        </div>
      )}

      {!loading && (
        <div className="flex flex-col gap-gutter-sm">
          <Button icon="notifications_active" busy={manualReminderBusy} onClick={() => void sendManualReminder()} className="min-h-[56px] w-full sm:w-auto sm:self-start">
            {manualReminderBusy ? t('dashboard.reminderSending') : t('dashboard.sendReminderNow')}
          </Button>
          {manualReminderNotice && <Notice role="status" icon="info">{manualReminderNotice}</Notice>}
        </div>
      )}
    </div>
  );
}
