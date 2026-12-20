import { useId, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import Disc from './Disc';
import Icon from './Icon';
import type { IconName } from './icons';
import type { Tone } from './tones';

const LINE = 'flex w-full flex-wrap items-center justify-between gap-gutter-sm rounded-xl p-gutter-md text-left';
const BOX = 'border bg-surface-container-lowest shadow-sm';
const EDGES = { none: 'border-outline-variant/50', look: 'border-secondary/40', info: 'border-tertiary/40' };
const PRESSED = ' transition-colors duration-100 hover:bg-surface-container-low active:bg-surface-container';

/** One line of a list: its drawing, its name (with the clock time before it), what is said about it, and its state on
 *  the right. With `to` or `onClick` the whole row is one button, and an arrow says that it leads somewhere; with `fold`
 *  it opens more under itself. `below` stays in sight under the line, in the same box. */
export default function Row({ icon, tone, time, title, children, badge, edge = 'none', to, onClick, fold, below }: {
  icon?: IconName; tone?: Tone; time?: string; title: ReactNode; children?: ReactNode; badge?: ReactNode;
  /** The colour of its state around it, for the few that stand out. */
  edge?: keyof typeof EDGES;
  to?: string; onClick?: () => void;
  /** The words for it ("Details"), and what opens: facts, read again at each opening, as in Fold (FoldCard.tsx). */
  fold?: { title: string; children: ReactNode };
  below?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const leads = to !== undefined || onClick !== undefined;
  const box = `${LINE} ${BOX} ${EDGES[edge]}`;
  const inside = (
    <>
      <span className="flex min-w-0 flex-[1_1_16rem] flex-wrap items-center gap-gutter-md">
        {icon && <Disc icon={icon} tone={tone ?? 'fine'} />}
        {/* Set very large, the words get the whole width under the drawing */}
        <span className="flex min-w-0 flex-[1_1_7rem] flex-col gap-gutter-xs">
          <span className="flex flex-wrap items-baseline gap-x-gutter-sm text-on-surface">
            {time && <span className="font-display text-title-md tabular-nums">{time}</span>}
            <span className="min-w-0 flex-[1_1_7rem] font-title text-title-md [overflow-wrap:anywhere]">{title}</span>
          </span>
          {children && <span className="block font-body text-body-md text-on-surface-variant [overflow-wrap:anywhere]">{children}</span>}
        </span>
        {leads && <Icon name="chevron_right" className="text-title-lg text-primary" />}
      </span>
      {badge}
    </>
  );
  if (to !== undefined) return <Link to={to} className={box + PRESSED}>{inside}</Link>;
  if (onClick) return <button type="button" onClick={onClick} className={box + PRESSED}>{inside}</button>;
  return (
    <div className={`rounded-xl ${BOX} ${EDGES[edge]}`}>
      {fold ? (
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls={id} className={LINE + PRESSED}>
          {inside}
          <span className="ml-auto inline-flex items-center gap-gutter-xs font-label text-label-md text-primary">
            {fold.title}<Icon name="expand_more" className={`text-title-md transition-transform ${open ? 'rotate-180' : ''}`} />
          </span>
        </button>
      ) : <div className={LINE}>{inside}</div>}
      {below && <div className="px-gutter-md pb-gutter-md empty:hidden">{below}</div>}
      {open && <div id={id} className="border-t border-outline-variant/40 p-gutter-md">{fold!.children}</div>}
    </div>
  );
}
