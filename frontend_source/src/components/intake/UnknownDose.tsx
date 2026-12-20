import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import Button from '../ui/Button';
import Card from '../ui/Card';
import Disc from '../ui/Disc';

/** A dose was changed, or may have been, and the list cannot be read: nobody knows what became of it, so it is not offered
 *  as if nothing had happened. */
export default function UnknownDose({ names, busy, onLook, className = '', children }: {
  names: string[]; busy: boolean; onLook: () => void; className?: string; children?: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <Card as="article" role="alert" raised edge="error" className={`gap-gutter-lg text-center ${className}`}>
      <div className="flex flex-col items-center gap-gutter-md">
        <Disc icon="help" tone="look" size="lg" />
        <div className="flex flex-col gap-gutter-xs">
          {names.map((name) => <p key={name} className="font-title text-title-lg text-on-surface [overflow-wrap:anywhere]">{name}</p>)}
          <p className="font-body text-body-lg text-pretty text-on-surface">{t('intakePage.unknown')}</p>
        </div>
      </div>
      <div className="flex flex-col gap-gutter-sm">
        <Button look="filled" icon="refresh" busy={busy} onClick={onLook} className="w-full">{t('intakePage.lookAgain')}</Button>
        {children}
      </div>
    </Card>
  );
}
