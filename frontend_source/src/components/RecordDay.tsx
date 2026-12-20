import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { DayCounts } from '../lib/record';
import { dayTitle } from '../lib/record-words';
import { readDoses, type IntakeRecord } from '../lib/record-doses';
import { isoDate } from '../lib/scan';
import RecordRows from './RecordRows';
import Button from './ui/Button';
import Notice from './ui/Notice';
import { Failed, Loading } from './ui/States';

/** What the Record says of today. Only doses whose time has come are read here: an empty today never means that nothing
 *  is planned. */
export function TodayNote({ empty }: { empty: boolean }) {
  const { t } = useTranslation();
  return (
    <Notice icon="schedule" action={<Button look="link" to="/today" end="chevron_right">{t('menu.today')}</Button>}>
      {t(empty ? 'record.todayEmpty' : 'record.todayOpen')}
    </Notice>
  );
}

/** The doses of some days, read when they are asked for; while they are read or could not be, that stands here instead. */
export function Doses({ start, end, children }: { start: string; end: string; children: (doses: IntakeRecord[]) => ReactNode }) {
  const { t } = useTranslation();
  const [doses, setDoses] = useState<IntakeRecord[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    readDoses(start, end).then((all) => { if (active) { setDoses(all); setFailed(false); } })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [start, end, attempt]);

  if (failed) return <Failed title={t('home.unknown')} onRetry={() => { setFailed(false); setAttempt((n) => n + 1); }} />;
  return doses ? children(doses) : <Loading />;
}

/** One day of the Record: every medicine by its time and what became of it. */
export default function RecordDay({ day, counts, previous, next, onChoose, onClose }: {
  day: string; counts: DayCounts | undefined; previous: string | null; next: string | null;
  onChoose: (day: string) => void;
  /** Back to the list of the last days, where there is one. */
  onClose?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const heading = useRef<HTMLHeadingElement>(null);
  const today = day === isoDate(new Date());

  // The day opens under the calendar: on a phone that is below the screen.
  useEffect(() => {
    const { top } = heading.current!.getBoundingClientRect();
    heading.current!.focus({ preventScroll: true });
    if (top < 0 || top > window.innerHeight / 2) heading.current!.scrollIntoView({ block: 'start' });
  }, [day]);

  return (
    <section aria-labelledby="record-day" className="flex flex-col gap-gutter-md">
      <div className="flex flex-col gap-gutter-xs">
        <h2 id="record-day" ref={heading} tabIndex={-1} className="font-headline text-headline-md text-on-surface focus:outline-none">
          {dayTitle(day, t, i18n.language)}
        </h2>
        {counts && counts.due > 0 && <p className="font-body text-body-lg text-on-surface-variant">{t('history.dosesTaken', { taken: counts.taken, due: counts.due })}</p>}
      </div>
      <Doses key={day} start={day} end={day}>
        {(doses) => (
          <>
            {today && <TodayNote empty={doses.length === 0} />}
            {doses.length > 0 ? <RecordRows doses={doses} /> : !today && <Notice icon="info">{t('record.emptyDay')}</Notice>}
          </>
        )}
      </Doses>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,8rem),1fr))] gap-gutter-sm">
        <Button icon="chevron_left" disabled={!previous} onClick={() => previous && onChoose(previous)}>{t('record.dayBefore')}</Button>
        <Button end="chevron_right" disabled={!next} onClick={() => next && onChoose(next)}>{t('record.dayAfter')}</Button>
      </div>
      {onClose && <Button onClick={onClose} className="min-h-[56px]">{t('record.allDays')}</Button>}
    </section>
  );
}
