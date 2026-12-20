import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import Button from './Button';
import Card from './Card';
import Icon from './Icon';
import type { IconName } from './icons';

const PLACE = 'mx-auto w-full max-w-xl items-center py-12 text-center';
const Words = ({ title, children }: { title: ReactNode; children?: ReactNode }) => (
  <>
    <h2 className="font-headline text-headline-md text-balance text-on-surface [overflow-wrap:anywhere]">{title}</h2>
    {children && <div className="font-body text-body-md text-pretty text-on-surface-variant">{children}</div>}
  </>
);

/** While a page or a part of it is read. */
export function Loading({ title, children }: { title?: string; children?: ReactNode }) {
  const { t } = useTranslation();
  return (
    <Card role="status" className={PLACE}>
      <Icon name="progress_activity" className="animate-spin text-headline-lg text-primary" />
      <Words title={title ?? t('common.loading')}>{children}</Words>
    </Card>
  );
}

/** Nothing there yet: says so, what will come here, and the one thing to do (`action`, a Button). */
export function Empty({ icon, title, action, children }: { icon: IconName; title: string; action?: ReactNode; children?: ReactNode }) {
  return (
    <Card className={PLACE}>
      <Icon name={icon} className="text-headline-lg text-primary" />
      <Words title={title}>{children}</Words>
      {action}
    </Card>
  );
}

/** It could not be read: what that means for the person, and a way to try again. Never old data in its place. */
export function Failed({ title, onRetry, children }: { title: string; onRetry?: () => void; children?: ReactNode }) {
  const { t } = useTranslation();
  return (
    <Card role="alert" edge="error" className={PLACE}>
      <Icon name="cloud_off" className="text-headline-lg text-error" />
      <Words title={title}>{children}</Words>
      {onRetry && <Button look="filled" onClick={onRetry}>{t('home.tryAgain')}</Button>}
    </Card>
  );
}
