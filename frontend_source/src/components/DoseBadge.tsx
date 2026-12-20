import type { ReactNode } from 'react';
import type { DayPart, DoseState } from '../lib/day-plan';
import { doseLook } from '../lib/dose-look';
import Badge from './ui/Badge';

/** A dose's state in words (lib/dose-words.ts) with its drawing and colour: the same badge wherever a dose is shown. */
export default function DoseBadge({ state, part, small, children }: {
  state: DoseState; part?: DayPart | null; small?: boolean; children: ReactNode;
}) {
  return (
    <Badge {...doseLook(state, part)} small={small}>
      {/* Breaks after a comma, not inside 08:05. */}
      <span className="[word-break:keep-all]">{children}</span>
    </Badge>
  );
}
