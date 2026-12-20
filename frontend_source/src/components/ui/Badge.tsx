import type { ReactNode } from 'react';
import Icon from './Icon';
import type { IconName } from './icons';
import { TONES, type Tone } from './tones';

/** A state in a few words, with its drawing (or a dot for "connected"): never a colour alone. A sentence is a Notice. */
export default function Badge({ tone, icon, dot = false, small = false, className = '', children }: {
  tone: Tone; icon?: IconName; dot?: boolean;
  /** In a row of a list. */
  small?: boolean;
  className?: string; children: ReactNode;
}) {
  return (
    <span className={`inline-flex max-w-full items-center gap-gutter-xs rounded-[20px] px-gutter-md py-gutter-xs font-label ${
      small ? 'text-label-sm' : 'text-label-md'} ${TONES[tone]} ${className}`}>
      {dot && <span aria-hidden="true" className="h-2.5 w-2.5 shrink-0 rounded-full bg-current" />}
      {icon && <Icon name={icon} />}
      <span className="min-w-0 [overflow-wrap:anywhere]">{children}</span>
    </span>
  );
}
