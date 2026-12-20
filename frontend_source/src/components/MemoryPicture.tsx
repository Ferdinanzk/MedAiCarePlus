import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { MemoryFact, MemoryGroup } from '../lib/memory-api';
import { around, lines, remembered, type Remembered } from '../lib/memory-groups';
import MemoryAbout from './MemoryAbout';
import MemoryPortrait from './MemoryPortrait';
import Card from './ui/Card';
import Icon from './ui/Icon';

// The places around me, as column and row of a 3 by 3 grid with me in the middle: people above and beside, topics below.
type Place = [column: number, row: number];
const PEOPLE: Place[][] = [
  [], [[2, 1]], [[1, 1], [3, 1]], [[1, 1], [2, 1], [3, 1]], [[1, 1], [3, 1], [1, 2], [3, 2]], [[1, 1], [2, 1], [3, 1], [1, 2], [3, 2]],
];
const MORE: Place = [3, 2];
const TOPICS: Place[][] = [[], [[2, 3]], [[1, 3], [3, 3]], [[1, 3], [2, 3], [3, 3]]];
/** Below this width (in letters of the chosen text size) three names no longer fit side by side: one under the other. */
const RING_REM = 17.5;

/** Who and what 小慈 remembers: me, and around me the people and topics, each with the number of its notes in words.
 *  Choosing one shows its notes in the picture's place, or beside it on a wide screen. */
export default function MemoryPicture({ groups, items, onChange }: {
  groups: MemoryGroup[];
  items: MemoryFact[];
  /** To the list, where notes are edited and deleted. */
  onChange: (group: Remembered) => void;
}) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<string | null>(null);
  const [page, setPage] = useState(0);
  const [ring, setRing] = useState(true);
  const left = useRef<string | null>(null);
  const picture = useRef<HTMLDivElement>(null);
  const { people, topics } = remembered(groups, items);
  const open = [...people, ...topics].find(group => group.id === selected);
  const { shown, more, turned } = around(people, page);

  useEffect(() => {
    const box = picture.current!;
    const observer = new ResizeObserver(() => {
      if (box.clientWidth) setRing(box.clientWidth >= RING_REM * parseFloat(getComputedStyle(document.documentElement).fontSize));
    });
    observer.observe(box);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {   // back at the picture: the keyboard stays with the one that was open
    if (open || !left.current) return;
    const buttons = [...picture.current!.querySelectorAll('button')];
    (buttons.find(button => button.dataset.id === left.current) ?? buttons[0])?.focus();
    left.current = null;
  }, [open]);

  const close = () => { left.current = selected; setSelected(null); };

  const turning = more > 0 || turned;
  const peoplePlaces = PEOPLE[turning && shown.length === 4 ? 5 : shown.length];
  const above = people.length > 0 ? 1 : 0;
  const rows = above + 1 + (topics.length > 0 ? 1 : 0);
  const at = ([column, row]: Place) => ring ? { gridColumn: column, gridRow: row - 1 + above } : undefined;

  // The ground of the card lies behind a name, so that no line runs through its letters
  const spot = (key: string, place: Place, drawing: ReactNode, words: ReactNode, onClick: () => void, on?: boolean) => (
    <button key={key} type="button" data-id={key} onClick={onClick} aria-pressed={on} style={at(place)}
      className={`relative flex min-w-0 items-center rounded-lg transition-colors duration-100 ${
        ring ? 'flex-col self-start bg-surface-container-lowest py-gutter-xs text-center'
          : 'w-full flex-wrap gap-x-gutter-md gap-y-gutter-xs bg-surface-container-low p-gutter-md text-left'} ${
        on ? 'lg:bg-surface-container-high' : 'hover:bg-surface-container-low'}`}>
      {drawing}
      <span className={`text-on-surface ${ring ? 'mt-gutter-xs w-full' : 'min-w-0 flex-[1_1_6rem]'}`}>{words}</span>
    </button>
  );
  const item = (group: Remembered, place: Place) => {
    const [relation, name] = lines(group, t);
    return spot(group.id, place, <MemoryPortrait group={group} />, <>
      {relation && <span className="block font-label text-label-sm text-on-surface-variant">{relation} </span>}
      <span className={`block font-title [overflow-wrap:anywhere] ${/\w{10}/.test(name) ? 'text-label-md' : 'text-title-md leading-snug'}`}>{name} </span>
      <span className="block font-label text-label-sm text-on-surface-variant">{t('memory.things', { count: group.notes.length })}</span>
    </>, () => setSelected(group.id), open?.id === group.id);
  };
  const places = [...peoplePlaces.slice(0, shown.length), ...(turning ? [MORE] : []), ...TOPICS[topics.length]];

  return (
    <div className="grid grid-cols-1 items-start gap-gutter-lg lg:grid-cols-2">
      <div className={open ? 'hidden lg:block' : ''}>
        <p className="pb-gutter-sm font-body text-body-lg text-on-surface-variant lg:hidden">{t('memory.choose')}</p>
        <Card as="div" tight raised>
          <div ref={picture} role="group" aria-label={t('memory.peopleView')}
            className={`relative ${ring ? 'grid grid-cols-3 gap-y-gutter-lg py-gutter-sm' : 'flex flex-col gap-gutter-sm'}`}
            style={ring ? { gridTemplateRows: `repeat(${rows}, minmax(0, 1fr))` } : undefined}>
            {ring && (
              <svg viewBox={`0 0 6 ${rows * 2}`} preserveAspectRatio="none" className="absolute inset-0 h-full w-full" aria-hidden="true">
                {places.map(([column, row]) => (
                  <line key={`${column}${row}`} x1="3" y1={above * 2 + 1} x2={column * 2 - 1} y2={(row - 2 + above) * 2 + 1}
                    stroke="var(--color-outline-variant)" strokeWidth="3" vectorEffect="non-scaling-stroke" />
                ))}
              </svg>
            )}
            <span aria-hidden="true" style={at([2, 2])}
              className="relative mx-auto flex h-24 w-24 items-center justify-center self-center rounded-full border-2 border-surface-container-lowest bg-primary font-headline text-headline-lg text-on-primary shadow-md">
              {t('memory.me')}
            </span>
            {shown.map((group, index) => item(group, peoplePlaces[index]))}
            {turning && spot('more', MORE,
              <span aria-hidden="true" className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full border-2 border-outline-variant bg-surface-container-lowest text-headline-lg text-primary">
                <Icon name={more > 0 ? 'group' : 'undo'} />
              </span>,
              <span className="block font-label text-label-md text-primary">{more > 0 ? t('memory.more', { count: more }) : t('memory.first')}</span>,
              () => setPage(more > 0 ? page + 1 : 0))}
            {topics.map((group, index) => item(group, TOPICS[topics.length][index]))}
          </div>
        </Card>
      </div>
      {open ? <MemoryAbout key={open.id} group={open} people={people} onSelect={setSelected} onBack={close} onChange={() => onChange(open)} /> : (
        <p className="hidden items-center justify-center gap-gutter-sm rounded-xl bg-surface-container-low px-gutter-lg py-12 font-body text-body-lg text-on-surface-variant lg:flex">
          <Icon name="arrow_back" className="text-title-lg text-primary" />{t('memory.choose')}
        </p>
      )}
    </div>
  );
}
