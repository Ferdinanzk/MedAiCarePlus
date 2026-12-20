import type { DayState } from '../../lib/record';
import Icon from './Icon';
import type { IconName } from './icons';

/** The one drawing of what became of a day (lib/record.ts decides which). */
const MARKS: Record<Exclude<DayState, 'none'>, { icon: IconName; box: string; ink: string }> = {
  all: { icon: 'check', box: 'bg-primary text-on-primary', ink: 'text-primary' },
  missed: { icon: 'close', box: 'bg-secondary-container text-on-secondary-container', ink: 'text-secondary' },
  awaiting: { icon: 'help', box: 'bg-secondary-container text-on-secondary-container', ink: 'text-secondary' },
  unrecorded: { icon: 'remove', box: 'border-2 border-dashed border-outline bg-surface-container-lowest text-on-surface-variant', ink: 'text-on-surface-variant' },
  skipped: { icon: 'remove', box: 'bg-surface-container-highest text-on-surface-variant', ink: 'text-on-surface-variant' },
  today: { icon: 'schedule', box: 'bg-tertiary-container text-on-tertiary-container', ink: 'text-tertiary' },
};

// Seven always fit beside each other, so these sizes follow the screen when the text is set larger.
const MARK = 'h-[min(2rem,8.5vw)] w-[min(2rem,8.5vw)] text-[min(1rem,4.2vw)]';

export function DayMark({ state }: { state: DayState }) {
  if (state === 'none') return <span className={MARK} />;
  const { icon, box } = MARKS[state];
  return <span className={`flex shrink-0 items-center justify-center rounded-full ${MARK} ${box}`}><Icon name={icon} /></span>;
}

export interface WeekDay {
  key: string;
  /** 一, 二 … */
  name: string;
  state: DayState;
  /** "4/4" ("24/25" breaks after the stroke); empty for a day without medicines. */
  count: string;
  /** The whole day in words, for a screen reader: 12月16日 星期三，有錯過. */
  words: string;
  onClick?: () => void;
  chosen?: boolean;
}

/** Seven days: the day's letter, its mark, how many were taken. */
export function Week({ days }: { days: WeekDay[] }) {
  return (
    <ul className="grid grid-cols-7 gap-[min(0.25rem,1vw)]">
      {days.map(({ key, name, state, count, words, onClick, chosen }) => {
        const ink = state === 'none' ? 'text-on-surface-variant' : MARKS[state].ink;
        const box = `flex w-full min-w-0 flex-col items-center gap-gutter-xs rounded-md bg-surface-container-lowest py-gutter-sm font-label text-[min(1rem,4vw)] leading-tight ${
          chosen ? 'border-2 border-primary' : state === 'today' ? 'border-2 border-tertiary/60' : 'border border-outline-variant/40'}`;
        const inside = (
          <>
            <span aria-hidden="true" className={state === 'today' ? 'text-tertiary' : 'text-on-surface-variant'}>{name}</span>
            <DayMark state={state} />
            <span aria-hidden="true" className={`min-h-[1.25em] max-w-full text-center tabular-nums ${ink}`}>{count.replace('/', '/\u200b')}</span>
          </>
        );
        return (
          <li key={key} className="flex min-w-0">
            {onClick ? <button type="button" onClick={onClick} aria-pressed={chosen} aria-label={words} className={box}>{inside}</button>
              : <span className={box}><span className="sr-only">{words}</span>{inside}</span>}
          </li>
        );
      })}
    </ul>
  );
}

/** Seven days to choose one of, for a page that shows one day at a time: the day's letter and its date. */
export function DayPick({ label, days, value, onChange }: {
  label: string;
  /** `words`: the whole day for a screen reader, 12月20日 星期日. */
  days: { date: string; name: string; number: number; words: string }[];
  value: string; onChange: (date: string) => void;
}) {
  return (
    <ul aria-label={label} className="grid grid-cols-7 gap-[min(0.25rem,1vw)]">
      {days.map(({ date, name, number, words }) => (
        <li key={date} className="flex min-w-0">
          <button type="button" aria-pressed={date === value} aria-label={words} onClick={() => onChange(date)}
            className={`flex min-h-[60px] w-full min-w-0 flex-col items-center justify-center gap-gutter-xs rounded-md border py-gutter-sm font-label text-[min(1rem,4vw)] font-semibold leading-tight transition-colors duration-100 ${
              date === value ? 'border-primary bg-primary text-on-primary'
                : 'border-outline-variant/40 bg-surface-container-lowest text-on-surface-variant hover:bg-surface-container-high'}`}>
            <span className="tracking-tight">{name}</span>
            <span className="font-display text-[min(1.125rem,4.6vw)] tabular-nums">{number}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}
