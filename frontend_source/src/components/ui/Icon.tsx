import { ICONS, type IconName } from './icons';

/** One drawing, as large as its own text size (text-title-md beside a line, text-title-lg in a button). It always stands
 *  beside a word, so a screen reader skips it. */
export default function Icon({ name, className = '' }: { name: IconName; className?: string }) {
  return (
    <svg viewBox="0 -960 960 960" fill="currentColor" aria-hidden="true" className={`h-[1em] w-[1em] shrink-0 ${className}`}>
      <path d={ICONS[name]} />
    </svg>
  );
}
