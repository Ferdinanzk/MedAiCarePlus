import { useTranslation } from 'react-i18next';
import { calendarDays, countDays, dateOf, dayState, everyDay, JUDGED, type DayCounts } from '../lib/record';
import { dayWords } from '../lib/record-words';
import { weekdayName } from '../lib/insights';
import { DayMark, Week } from './ui/Week';

const WEEKDAYS = [1, 2, 3, 4, 5, 6, 7];

/** What the marks mean, with how many days have each. `brief`, beside seven days: a tick needs no word there. */
export function MarkWords({ days, today, brief = false }: { days: DayCounts[]; today: string; brief?: boolean }) {
  const { t } = useTranslation();
  const counted = countDays(days, today);
  const said = JUDGED.filter((state) => (counted[state] > 0 || (!brief && state === 'missed' && counted.all > 0)) && !(brief && state === 'all'));
  if (said.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-x-gutter-md gap-y-gutter-sm font-body text-body-md text-on-surface">
      {said.map((state) => (
        <li key={state} className="flex items-center gap-gutter-sm">
          <DayMark state={state} />
          <span>{t(`record.day.${state}`)} <span className="whitespace-nowrap font-label text-label-md">{t('record.days', { count: counted[state] })}</span></span>
        </li>
      ))}
    </ul>
  );
}

interface Choosing { chosen: string | null; onChoose: (day: string) => void }

/** The last seven days beside each other. */
export function RecordStrip({ start, end, today, days, chosen, onChoose }: { start: string; end: string; today: string; days: DayCounts[] } & Choosing) {
  const { t, i18n } = useTranslation();
  const byDay = new Map(days.map((counts) => [counts.day, counts]));
  return (
    <Week days={everyDay(start, end).map((iso) => {
      const counts = byDay.get(iso);
      const state = dayState(counts, iso, today);
      return {
        key: iso, state, name: new Intl.DateTimeFormat(i18n.language, { weekday: 'narrow' }).format(dateOf(iso)),
        count: counts?.due ? `${counts.taken}/${counts.due}` : '', words: dayWords(iso, state, t, i18n.language),
        onClick: () => onChoose(iso), chosen: chosen === iso,
      };
    })} />
  );
}

/** Months of one mark per day: a tick when every medicine was taken, another shape and word for anything else. */
export default function RecordCalendar({ start, end, today, days, chosen, onChoose }: {
  start: string; end: string; today: string; days: DayCounts[];
} & Choosing) {
  const { t, i18n } = useTranslation();
  const byDay = new Map(days.map((counts) => [counts.day, counts]));
  const all = everyDay(start, end);
  const months = [...new Set(all.map((iso) => iso.slice(0, 7)))];

  return (
    <div className="flex flex-col gap-gutter-md">
      {months.map((month) => {
        const of = all.filter((iso) => iso.startsWith(month));
        return (
          <section key={month} aria-label={dateOf(of[0]).toLocaleDateString(i18n.language, { year: 'numeric', month: 'long' })} className="flex flex-col gap-gutter-xs">
            <h3 className="font-title text-title-md text-on-surface">{dateOf(of[0]).toLocaleDateString(i18n.language, { month: 'long' })}</h3>
            <div className="grid grid-cols-7 gap-[min(0.25rem,1vw)] text-center font-label text-[min(1rem,4vw)] leading-tight">
              {WEEKDAYS.map((weekday) => (
                <span key={weekday} aria-hidden="true" className="pb-gutter-xs text-on-surface-variant">{weekdayName(weekday, i18n.language, 'narrow')}</span>
              ))}
              {calendarDays(of[0], of[of.length - 1]).map((iso, index) => {
                if (!iso) return <span key={`blank-${index}`} />;
                const state = dayState(byDay.get(iso), iso, today);
                return (
                  <button key={iso} type="button" onClick={() => onChoose(iso)} aria-pressed={chosen === iso} aria-label={dayWords(iso, state, t, i18n.language)}
                    className={`flex min-w-0 flex-col items-center gap-gutter-xs rounded-md bg-surface-container-lowest py-gutter-xs ${
                      chosen === iso ? 'border-2 border-primary' : state === 'today' ? 'border-2 border-tertiary/60' : 'border border-outline-variant/40'}`}>
                    <span className={`tabular-nums ${state === 'today' ? 'text-tertiary' : 'text-on-surface'}`}>{dateOf(iso).getDate()}</span>
                    <DayMark state={state} />
                  </button>
                );
              })}
            </div>
          </section>
        );
      })}
      <MarkWords days={days} today={today} />
    </div>
  );
}
