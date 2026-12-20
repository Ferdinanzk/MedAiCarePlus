import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { dayPart, dayPlan } from '../lib/day-plan';
import { doseLook } from '../lib/dose-look';
import { doseWords, takenWords } from '../lib/dose-words';
import { clockTime } from '../lib/doses';
import { lastTaken } from '../lib/next-step';
import type { useTodayDoses } from '../hooks/useTodayDoses';
import { LastTaken } from './NextMedicine';
import { SectionTitle } from './ui/Heading';
import Icon from './ui/Icon';

/** Today's times side by side, each with what became of it; a phone moves them sideways, and has the time that counts now
 *  in sight. Nothing when the day could not be read: an old answer could have somebody take a medicine twice. */
export default function TodayStrip({ today, now, protection }: {
  today: ReturnType<typeof useTodayDoses>; now: number; protection: boolean | null;
}) {
  const { t, i18n } = useTranslation();
  const strip = useRef<HTMLUListElement>(null);
  const current = useRef<HTMLLIElement>(null);
  const plan = today.loading || today.failed ? [] : dayPlan(today.medications, now, protection !== false);
  const at = plan.findIndex(({ kind }) => kind === 'now');
  const shown = at >= 0 ? at : plan.findIndex(({ kind }) => kind !== 'closed');

  useEffect(() => {   // only as far as it takes to have the time that counts in sight, with a little of the next one
    const list = strip.current, item = current.current;
    if (list && item) list.scrollLeft = Math.max(0, item.offsetLeft - list.offsetLeft + item.offsetWidth - list.clientWidth + 24);
  }, [shown]);

  if (plan.length === 0) return null;
  // While there is a medicine to take, its card says only that; what was taken before stands here.
  const last = plan[at]?.doses[0].state === 'due' ? lastTaken(today.medications) : undefined;
  return (
    <section aria-labelledby="today-strip" className="flex flex-col gap-gutter-sm">
      <SectionTitle id="today-strip" to="/today" more={t('common.viewAll')}>{t('home.schedule')}</SectionTitle>
      <ul ref={strip} className="no-scrollbar flex items-stretch gap-gutter-sm overflow-x-auto pb-gutter-xs lg:grid lg:overflow-visible lg:[grid-template-columns:repeat(auto-fill,minmax(8rem,1fr))]">
        {plan.map((slot, index) => {
          const { doses, kind } = slot;
          const { state } = doses[0];   // what needs the person first (day-plan sorts them)
          const over = doses.every((planned) => planned.state === 'taken');
          const words = over ? takenWords(doses.map(({ dose }) => dose), t) : doseWords(doses[0], t, i18n.language).title;
          const part = slot.at ? dayPart(slot.at) : null;
          const icon = kind === 'now' && state === 'due' ? 'notifications_active_fill' : state === 'taken' ? 'check_circle_fill'
            : doseLook(state, part).icon;
          const quiet = kind === 'later' || state === 'skipped';
          const ink = kind === 'now' || state === 'taken' ? 'text-primary' : quiet ? 'text-on-surface-variant' : 'text-on-secondary-container';
          return (
            <li key={doses[0].dose.id} ref={index === shown ? current : undefined} aria-current={kind === 'now' ? 'time' : undefined}
              className={`flex w-[9rem] shrink-0 flex-col lg:w-auto gap-gutter-xs rounded-lg p-gutter-md ${
                kind === 'now' ? 'border-2 border-primary/60 bg-surface-variant/70'
                  : `border border-outline-variant/40 ${quiet ? 'bg-surface-container-low' : 'bg-surface-container-lowest'}`}`}>
              <span className={`flex items-center justify-between gap-gutter-xs text-title-md ${kind === 'now' ? 'text-primary' : 'text-on-surface-variant'}`}>
                <span className={slot.at ? 'font-display tabular-nums' : 'font-title'}>{slot.at ? clockTime(slot.at) : t('today.noTime')}</span>
                <Icon name={icon} className={ink} />
              </span>
              <span className="flex flex-wrap gap-x-gutter-sm font-label text-label-md text-on-surface">
                {part && <span>{t(`today.parts.${part}`)}</span>}{doses.length > 1 && <span>{t('today.count', { count: doses.length })}</span>}
              </span>
              <span className={`font-label text-label-sm text-balance [word-break:keep-all] [overflow-wrap:anywhere] ${ink}`}>{words}</span>
            </li>
          );
        })}
      </ul>
      {last && <LastTaken dose={last} />}
    </section>
  );
}
