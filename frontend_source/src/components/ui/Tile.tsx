import { useId } from 'react';
import { Link } from 'react-router-dom';
import Disc from './Disc';
import type { IconName } from './icons';
import type { Tone } from './tones';

/** A page behind a large tile: its drawing, its name, what is there. `wide` fills the row under an even number of them. */
export default function Tile({ to, icon, tone = 'fine', title, help, wide = false }: {
  to: string; icon: IconName; tone?: Tone; title: string; help: string; wide?: boolean;
}) {
  const id = useId();
  return (
    <Link to={to} aria-labelledby={`${id}-title`} aria-describedby={`${id}-help`}
      className={`flex h-full gap-gutter-sm rounded-lg border border-outline-variant/50 bg-surface-container-lowest p-gutter-md shadow-sm transition-colors duration-100 hover:bg-surface-container-low active:bg-surface-container ${
        wide ? 'flex-row items-center gap-gutter-md' : 'flex-col justify-between'}`}>
      <Disc icon={icon} tone={tone} square />
      <span className="flex min-w-0 flex-col gap-gutter-xs">
        <span id={`${id}-title`} className="font-title text-title-md text-on-surface [overflow-wrap:anywhere]">{title}</span>
        <span id={`${id}-help`} className="font-body text-body-md text-on-surface-variant [overflow-wrap:anywhere]">{help}</span>
      </span>
    </Link>
  );
}
