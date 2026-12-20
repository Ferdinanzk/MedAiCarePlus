import type { HTMLAttributes, ReactNode } from 'react';
import Icon from './Icon';
import type { IconName } from './icons';

const INK = { info: 'text-tertiary', look: 'text-secondary', fine: 'text-primary', error: 'text-error' };

/** Something to know, in a sentence, without shouting: a grey box with one drawing. `action` is one `link` Button. Give it
 *  role="status", or role="alert" when something just failed. */
export default function Notice({ icon, tone = 'info', title, action, className = '', children, ...rest }: {
  icon: IconName; tone?: keyof typeof INK; title?: ReactNode; action?: ReactNode; className?: string; children?: ReactNode;
} & Omit<HTMLAttributes<HTMLDivElement>, 'title' | 'children' | 'className'>) {
  const plain = !title && !action;
  return (
    <div {...rest} className={`flex ${plain ? 'items-center' : 'items-start'} gap-gutter-sm rounded-md border bg-surface-container-low px-gutter-md py-gutter-sm ${
      tone === 'error' ? 'border-error/40' : 'border-outline-variant/50'} ${className}`}>
      <Icon name={icon} className={`text-title-md ${plain ? '' : 'mt-[0.1875rem]'} ${INK[tone]}`} />
      <div className="min-w-0 flex-1 font-body text-body-md text-pretty text-on-surface-variant [overflow-wrap:anywhere]">
        {title && <p className="font-title text-title-md text-on-surface">{title}</p>}
        {children}
        {action && <div className="-mb-gutter-sm -ml-gutter-sm">{action}</div>}
      </div>
    </div>
  );
}
