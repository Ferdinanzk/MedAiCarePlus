import type { ReactNode } from 'react';

const LOOKS = {
  said: 'bg-surface-container-lowest text-on-surface',
  mine: 'bg-primary text-on-primary',
  /** Words that raised the safety alert: a second line around them, and the words `below` say so. */
  flagged: 'bg-primary text-on-primary ring-2 ring-error ring-offset-2 ring-offset-surface-container-low',
  /** Written, but never said aloud. */
  unsaid: 'border border-dashed border-outline text-on-surface-variant',
};

/** What somebody said, with the time and who under it. `mine` is the patient's: green, on the right. `below`: what is
 *  known about these words, one line each. */
export default function Bubble({ mine = false, look = mine ? 'mine' : 'said', meta, below, children }: {
  mine?: boolean; look?: keyof typeof LOOKS; meta?: ReactNode; below?: ReactNode; children: ReactNode;
}) {
  return (
    <div className={`flex max-w-[88%] flex-col gap-gutter-xs ${mine ? 'items-end self-end' : 'items-start'}`}>
      <div className={`rounded-xl p-gutter-md font-body text-body-lg [overflow-wrap:anywhere] ${mine ? 'rounded-tr-sm' : 'rounded-tl-sm'} ${LOOKS[look]}`}>
        {children}
      </div>
      {meta && <span className="font-label text-label-sm tabular-nums text-on-surface-variant">{meta}</span>}
      {below}
    </div>
  );
}
