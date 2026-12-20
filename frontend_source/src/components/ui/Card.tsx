import type { HTMLAttributes, ReactNode } from 'react';
import Icon from './Icon';
import type { IconName } from './icons';

const EDGES = {
  none: 'border border-outline-variant/50',
  /** The one the person is busy with: the medicine to take now, the chosen one. */
  now: 'border-2 border-primary/60',
  /** The one that comes next, or is open. */
  info: 'border-2 border-tertiary/50',
  /** It went wrong. */
  error: 'border border-error/40',
};

const PRESSED = 'w-full text-left transition-colors duration-100 hover:bg-surface-container active:bg-surface-container-high';

/** One thing of the page: white, or grey (`soft`) when it is over, less important, or holds white boxes itself. */
export default function Card({ as: As = 'section', soft = false, tight = false, raised = false, edge = 'none', className = '', children, ...rest }: {
  /** `button`: the whole card is pressed, one of a list to choose from. */
  as?: 'section' | 'article' | 'div' | 'li' | 'form' | 'button';
  soft?: boolean;
  /** One of a list: less room around a few lines. */
  tight?: boolean;
  /** The most important card of the page. */
  raised?: boolean;
  edge?: keyof typeof EDGES;
  className?: string;
  children: ReactNode;
} & Omit<HTMLAttributes<HTMLElement>, 'className' | 'children'>) {
  return (
    <As {...(As === 'button' ? { type: 'button' } : {})} {...rest} className={`flex flex-col rounded-xl ${tight ? 'gap-gutter-xs p-gutter-md' : 'gap-gutter-md p-gutter-lg'} ${
      soft ? 'bg-surface-container-low' : 'bg-surface-container-lowest'} ${raised ? 'shadow-md' : 'shadow-sm'} ${EDGES[edge]} ${
      As === 'button' ? PRESSED : ''} ${className}`}>
      {children}
    </As>
  );
}

/** The box inside a card that holds its facts: grey in a white card, white (`white`) in a grey one. */
export function Panel({ white = false, className = '', children }: { white?: boolean; className?: string; children: ReactNode }) {
  return (
    <div className={`flex flex-col gap-gutter-xs rounded-lg p-gutter-md ${
      white ? 'border border-outline-variant/40 bg-surface-container-lowest' : 'bg-surface-container-low'} ${className}`}>
      {children}
    </div>
  );
}

/** One fact in a panel: a drawing and a line of text. */
export function Fact({ icon, look = false, children }: {
  icon: IconName;
  /** Something is wrong with it. */
  look?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="flex items-start gap-gutter-sm font-body text-body-md text-on-surface">
      <Icon name={icon} className={`mt-[0.1875rem] text-title-md ${look ? 'text-secondary' : 'text-primary'}`} />
      <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">{children}</div>
    </div>
  );
}
