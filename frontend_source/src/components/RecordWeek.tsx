import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { listTitle } from '../lib/record-words';
import { dayOf, type IntakeRecord } from '../lib/record-doses';
import { isoDate } from '../lib/scan';
import { Doses, TodayNote } from './RecordDay';
import RecordRows from './RecordRows';
import Button from './ui/Button';
import Notice from './ui/Notice';
import { Empty } from './ui/States';
import { Choices } from './ui/Steps';

const KINDS = ['all', 'taken', 'rest'] as const;
type Kind = typeof KINDS[number];

/** How many days stand open at first, and how many more each time: never a long list of old things. */
const DAYS = 2;

function List({ doses }: { doses: IntakeRecord[] }) {
  const { t, i18n } = useTranslation();
  const [kind, setKind] = useState<Kind>('all');
  const [shown, setShown] = useState(DAYS);
  const today = isoDate(new Date());
  if (doses.length === 0) {
    return (
      <Empty icon="history" title={t('record.willCome')} action={<Button to="/today" className="min-h-[56px]">{t('menu.today')}</Button>}>
        {t('record.todayEmpty')}
      </Empty>
    );
  }
  const days = new Map<string, IntakeRecord[]>(kind === 'all' ? [[today, []]] : []);
  for (const dose of doses) {
    if (kind !== 'all' && (dose.status === 'taken') !== (kind === 'taken')) continue;
    days.set(dayOf(dose), [...(days.get(dayOf(dose)) ?? []), dose]);
  }
  const newest = [...days].sort(([a], [b]) => (a < b ? 1 : -1));
  return (
    <div className="flex flex-col gap-section">
      <Choices label={t('record.show')} value={kind} onChange={(next) => { setKind(next); setShown(DAYS); }}
        options={KINDS.map((value) => ({ value, label: t(`record.kind.${value}`) }))} />
      {newest.length === 0 && <Notice icon="info">{t('record.noneOfKind')}</Notice>}
      {newest.slice(0, shown).map(([day, of]) => (
        <section key={day} aria-labelledby={`record-${day}`} className="flex flex-col gap-gutter-sm">
          <h2 id={`record-${day}`} className="font-title text-title-md text-on-surface-variant">{listTitle(day, t, i18n.language)}</h2>
          {of.length > 0 && <RecordRows doses={of} />}
          {day === today && kind === 'all' && <TodayNote empty={of.length === 0} />}
        </section>
      ))}
      {newest.length > shown && (
        <Button end="expand_more" onClick={() => setShown(shown + DAYS)} className="min-h-[56px] w-full">{t('record.older')}</Button>
      )}
    </div>
  );
}

/** The doses of the last days, the newest first, all of them or only the taken or the other ones. */
export default function RecordWeek({ start, end }: { start: string; end: string }) {
  return <Doses start={start} end={end}>{(doses) => <List doses={doses} />}</Doses>;
}
