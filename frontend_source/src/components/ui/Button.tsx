import type { ButtonHTMLAttributes, ReactNode } from 'react';
import { Link, type LinkProps } from 'react-router-dom';
import { LOOKS, type Look } from './buttons';
import Icon from './Icon';
import type { IconName } from './icons';

type ButtonProps = {
  /** See buttons.ts for which one when. */
  look?: Look;
  icon?: IconName;
  /** A drawing after the words: where it leads, or that it folds open. */
  end?: IconName;
  /** Working: the drawing turns and it cannot be pressed again. */
  busy?: boolean;
  /** It has just come up under the finger (useSettled): it looks ready, and does nothing yet. */
  asleep?: boolean;
  className?: string;
  children: ReactNode;
} & (({ to: LinkProps['to'] } & Omit<LinkProps, 'to' | 'children' | 'className'>)
  | Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'children' | 'className'>);

/** Every button; with `to` a link that looks like one. `className` is for its place (w-full, flex-1), never its look. */
export default function Button({ look = 'outlined', icon, end, busy = false, asleep = false, className = '', children, ...rest }: ButtonProps) {
  const drawn = `${LOOKS[look]} ${className}`;
  const inside = (
    <>
      {busy ? <Icon name="progress_activity" className="animate-spin text-title-lg" />
        : icon && <Icon name={icon} className={look === 'small' || look === 'smallNow' ? 'text-title-md' : 'text-title-lg'} />}
      <span className="min-w-0 [overflow-wrap:anywhere]">{children}</span>
      {end && <Icon name={end} className="text-title-md" />}
    </>
  );
  if ('to' in rest) return <Link {...rest} className={drawn}>{inside}</Link>;
  return (
    <button type="button" {...rest} {...(asleep && { type: 'button' as const, onClick: undefined, 'aria-disabled': true })} disabled={rest.disabled || busy} className={drawn}>
      {inside}
    </button>
  );
}
